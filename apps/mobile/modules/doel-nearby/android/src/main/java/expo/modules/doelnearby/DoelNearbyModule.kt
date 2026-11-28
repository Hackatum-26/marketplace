package expo.modules.doelnearby

import android.Manifest
import android.os.Build
import android.os.Handler
import android.os.Looper
import com.google.android.gms.common.ConnectionResult
import com.google.android.gms.common.GoogleApiAvailability
import com.google.android.gms.nearby.Nearby
import com.google.android.gms.nearby.connection.AdvertisingOptions
import com.google.android.gms.nearby.connection.ConnectionInfo
import com.google.android.gms.nearby.connection.ConnectionLifecycleCallback
import com.google.android.gms.nearby.connection.ConnectionResolution
import com.google.android.gms.nearby.connection.ConnectionsClient
import com.google.android.gms.nearby.connection.DiscoveredEndpointInfo
import com.google.android.gms.nearby.connection.DiscoveryOptions
import com.google.android.gms.nearby.connection.EndpointDiscoveryCallback
import com.google.android.gms.nearby.connection.Payload
import com.google.android.gms.nearby.connection.PayloadCallback
import com.google.android.gms.nearby.connection.PayloadTransferUpdate
import com.google.android.gms.nearby.connection.Strategy
import com.google.android.gms.tasks.Task
import com.google.android.gms.tasks.Tasks
import expo.modules.kotlin.Promise
import expo.modules.kotlin.functions.Queues
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

private const val MAX_UPDATE_BYTES = 1500
private const val SERVICE_PREFIX = "org.doel.site.crew.v1."

class DoelNearbyModule : Module() {
  private var client: ConnectionsClient? = null
  private var lifecycle: ConnectionLifecycleCallback? = null
  private var generation = 0
  private var displayName = ""
  private val pending = mutableSetOf<String>()
  private val approved = mutableSetOf<String>()
  private val connected = mutableSetOf<String>()

  override fun definition() = ModuleDefinition {
    Name("DoelNearby")
    Events(
      "onPeerFound", "onPeerLost", "onPairing", "onConnected", "onDisconnected",
      "onUpdate", "onTransferFailed"
    )

    Function("available") {
      val context = appContext.reactContext
      context != null && GoogleApiAvailability.getInstance().isGooglePlayServicesAvailable(context) ==
        ConnectionResult.SUCCESS
    }

    Function("requiredPermissions") {
      val sdk = Build.VERSION.SDK_INT
      buildList {
        if (sdk <= 32) {
          add(Manifest.permission.ACCESS_COARSE_LOCATION)
          if (sdk >= 29) add(Manifest.permission.ACCESS_FINE_LOCATION)
        }
        if (sdk >= 31) {
          add(Manifest.permission.BLUETOOTH_ADVERTISE)
          add(Manifest.permission.BLUETOOTH_CONNECT)
          add(Manifest.permission.BLUETOOTH_SCAN)
        }
        if (sdk >= 33) add(Manifest.permission.NEARBY_WIFI_DEVICES)
        val target = appContext.reactContext?.applicationInfo?.targetSdkVersion ?: 0
        if (sdk >= 37 && target >= 37) add("android.permission.ACCESS_LOCAL_NETWORK")
      }
    }

    AsyncFunction("start") { name: String, site: String, promise: Promise ->
      startCluster(name, site, promise)
    }.runOnQueue(Queues.MAIN)

    AsyncFunction("stop") {
      stopCluster()
    }.runOnQueue(Queues.MAIN)

    AsyncFunction("connect") { endpoint: String, promise: Promise ->
      val connection = client
      val callbacks = lifecycle
      if (connection == null || callbacks == null) {
        promise.reject("ERR_NEARBY_INACTIVE", "Start Nearby Sync first.", null)
      } else {
        complete(connection.requestConnection(displayName, endpoint, callbacks), promise)
      }
    }.runOnQueue(Queues.MAIN)

    AsyncFunction("respond") { endpoint: String, accept: Boolean, promise: Promise ->
      val connection = client
      if (connection == null || !pending.remove(endpoint)) {
        promise.reject("ERR_NEARBY_PAIRING", "The pairing request has expired.", null)
      } else if (accept) {
        approved.add(endpoint)
        val session = generation
        val acceptance = connection.acceptConnection(endpoint, payloads(session))
        acceptance.addOnFailureListener {
          if (session == generation) approved.remove(endpoint)
        }
        complete(acceptance, promise)
      } else {
        approved.remove(endpoint)
        complete(connection.rejectConnection(endpoint), promise)
      }
    }.runOnQueue(Queues.MAIN)

    AsyncFunction("send") { endpoint: String, update: String, promise: Promise ->
      val connection = client
      val data = update.toByteArray(Charsets.UTF_8)
      if (connection == null || endpoint !in connected || data.size > MAX_UPDATE_BYTES) {
        promise.reject("ERR_NEARBY_SEND", "The update could not be sent to that device.", null)
      } else {
        complete(connection.sendPayload(endpoint, Payload.fromBytes(data)), promise)
      }
    }.runOnQueue(Queues.MAIN)

    OnDestroy {
      // Google callbacks and the exposed operations run on the main thread.
      Handler(Looper.getMainLooper()).post { stopCluster() }
    }
  }

  private fun startCluster(name: String, site: String, promise: Promise) {
    val context = appContext.reactContext
    if (context == null || !site.matches(Regex("[a-z0-9-]{1,60}")) || name.isBlank()) {
      promise.reject("ERR_NEARBY_START", "This site could not start Nearby Sync.", null)
      return
    }

    stopCluster()
    val session = generation
    val connection = Nearby.getConnectionsClient(context)
    val callbacks = connectionEvents(session)
    val service = SERVICE_PREFIX + site
    client = connection
    displayName = name
    lifecycle = callbacks

    try {
      val advertising = connection.startAdvertising(
        name, service, callbacks, AdvertisingOptions.Builder().setStrategy(Strategy.P2P_CLUSTER).build()
      )
      val discovery = connection.startDiscovery(
        service, discoveryEvents(session), DiscoveryOptions.Builder().setStrategy(Strategy.P2P_CLUSTER).build()
      )
      Tasks.whenAll(advertising, discovery).addOnCompleteListener { task ->
        if (generation != session) {
          promise.reject("ERR_NEARBY_STOPPED", "Nearby Sync stopped.", null)
        } else if (task.isSuccessful) {
          promise.resolve(null)
        } else {
          stopCluster()
          promise.reject("ERR_NEARBY_START", "Turn on Bluetooth and Wi-Fi, then try again.", task.exception)
        }
      }
    } catch (error: Exception) {
      stopCluster()
      promise.reject("ERR_NEARBY_START", "Turn on Bluetooth and Wi-Fi, then try again.", error)
    }
  }

  private fun stopCluster() {
    generation += 1
    pending.clear()
    approved.clear()
    connected.clear()
    client?.apply {
      stopAdvertising()
      stopDiscovery()
      stopAllEndpoints()
    }
    client = null
    lifecycle = null
  }

  private fun discoveryEvents(session: Int) = object : EndpointDiscoveryCallback() {
    override fun onEndpointFound(endpointId: String, info: DiscoveredEndpointInfo) {
      if (session == generation) {
        sendEvent("onPeerFound", mapOf("id" to endpointId, "name" to info.endpointName))
      }
    }

    override fun onEndpointLost(endpointId: String) {
      if (session == generation) sendEvent("onPeerLost", mapOf("id" to endpointId))
    }
  }

  private fun connectionEvents(session: Int) = object : ConnectionLifecycleCallback() {
    override fun onConnectionInitiated(endpointId: String, info: ConnectionInfo) {
      if (session != generation) return
      pending.add(endpointId)
      sendEvent("onPairing", mapOf(
        "id" to endpointId, "name" to info.endpointName, "code" to info.authenticationDigits
      ))
    }

    override fun onConnectionResult(endpointId: String, result: ConnectionResolution) {
      if (session != generation) return
      pending.remove(endpointId)
      if (result.status.isSuccess && approved.remove(endpointId)) {
        connected.add(endpointId)
        sendEvent("onConnected", mapOf("id" to endpointId))
      } else {
        approved.remove(endpointId)
        if (result.status.isSuccess) client?.disconnectFromEndpoint(endpointId)
        sendEvent("onDisconnected", mapOf("id" to endpointId, "failed" to true))
      }
    }

    override fun onDisconnected(endpointId: String) {
      if (session != generation) return
      pending.remove(endpointId)
      approved.remove(endpointId)
      connected.remove(endpointId)
      sendEvent("onDisconnected", mapOf("id" to endpointId, "failed" to false))
    }
  }

  private fun payloads(session: Int) = object : PayloadCallback() {
    override fun onPayloadReceived(endpointId: String, payload: Payload) {
      if (session != generation || (endpointId !in connected && endpointId !in approved)) return
      val data = payload.asBytes() ?: return
      if (data.size <= MAX_UPDATE_BYTES) {
        sendEvent("onUpdate", mapOf("id" to endpointId, "data" to data.toString(Charsets.UTF_8)))
      }
    }

    override fun onPayloadTransferUpdate(endpointId: String, update: PayloadTransferUpdate) {
      if (session == generation && endpointId in connected &&
        update.status == PayloadTransferUpdate.Status.FAILURE
      ) {
        sendEvent("onTransferFailed", mapOf("id" to endpointId))
      }
    }
  }

  private fun complete(task: Task<Void>, promise: Promise) {
    task.addOnSuccessListener { promise.resolve(null) }
    task.addOnFailureListener { promise.reject("ERR_NEARBY", "Nearby Sync could not complete that action.", it) }
  }
}
