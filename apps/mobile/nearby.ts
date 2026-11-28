import { requireOptionalNativeModule } from "expo";
import { useEffect, useRef, useState } from "react";
import { AppState, PermissionsAndroid, Platform, type Permission } from "react-native";

import { decodeEvent, encodeEvent, SITE_ID, type SiteEvent } from "./site";

export type Peer = { id: string; name: string };
export type Pairing = Peer & { code: string };

type NativeEvents = {
  onPeerFound: Peer;
  onPeerLost: { id: string };
  onPairing: Pairing;
  onConnected: { id: string };
  onDisconnected: { id: string; failed: boolean };
  onUpdate: { id: string; data: string };
  onTransferFailed: { id: string };
};

interface NearbyModule {
  available(): boolean;
  requiredPermissions(): Permission[];
  start(name: string, site: string): Promise<void>;
  stop(): Promise<void>;
  connect(endpoint: string): Promise<void>;
  respond(endpoint: string, accept: boolean): Promise<void>;
  send(endpoint: string, update: string): Promise<void>;
  addListener<K extends keyof NativeEvents>(
    event: K,
    listener: (value: NativeEvents[K]) => void,
  ): { remove(): void };
}

const radio = Platform.OS === "android" ? requireOptionalNativeModule<NearbyModule>("DoelNearby") : null;

export function useNearbySync(options: {
  read: () => SiteEvent[];
  receive: (event: SiteEvent) => Promise<boolean>;
}) {
  const log = useRef(options);
  log.current = options;
  const active = useRef(false);
  const session = useRef(0);
  const connected = useRef(new Map<string, Peer>());
  const pairingNames = useRef(new Map<string, string>());
  const [enabled, setEnabled] = useState(false);
  const [starting, setStarting] = useState(false);
  const [peers, setPeers] = useState<Peer[]>([]);
  const [pairings, setPairings] = useState<Pairing[]>([]);
  const [crew, setCrew] = useState<Peer[]>([]);
  const [error, setError] = useState("");

  function stop() {
    if (!radio) return;
    session.current += 1;
    active.current = false;
    connected.current.clear();
    pairingNames.current.clear();
    setEnabled(false);
    setStarting(false);
    setPeers([]);
    setPairings([]);
    setCrew([]);
    setError("");
    void radio.stop().catch(() => {});
  }

  async function start(name: string) {
    if (!radio || starting || active.current) return;
    const attempt = ++session.current;
    setStarting(true);
    setError("");
    try {
      if (!radio.available()) {
        setError("Google Play services is unavailable on this phone. You can share by QR.");
        return;
      }
      const permissions = Object.values(await PermissionsAndroid.requestMultiple(radio.requiredPermissions()));
      if (session.current !== attempt) return;
      if (permissions.some((permission) => permission !== PermissionsAndroid.RESULTS.GRANTED)) {
        setError("Allow Nearby devices access in system settings to connect.");
        return;
      }
      active.current = true;
      await radio.start(name, SITE_ID);
      if (session.current === attempt) setEnabled(true);
    } catch (cause) {
      if (session.current === attempt) {
        stop();
        setError(cause instanceof Error ? cause.message : "Nearby Sync could not start.");
      }
    } finally {
      if (session.current === attempt) setStarting(false);
    }
  }

  async function connect(peer: Peer) {
    if (!radio || !active.current) return;
    setError("");
    try {
      await radio.connect(peer.id);
    } catch {
      if (active.current && !connected.current.has(peer.id)) setError("Could not contact that phone. Try again.");
    }
  }

  async function respond(pairing: Pairing, accept: boolean) {
    if (!radio || !active.current) return;
    setPairings((current) => current.filter((item) => item.id !== pairing.id));
    try {
      await radio.respond(pairing.id, accept);
    } catch {
      if (active.current) setError("The pairing request expired. Connect again.");
    }
  }

  function send(endpoint: string, event: SiteEvent) {
    if (!radio || !active.current || !connected.current.has(endpoint)) return Promise.resolve();
    return radio.send(endpoint, encodeEvent(event)).catch(() => {
      if (active.current && connected.current.has(endpoint)) {
        setError("An update could not be sent. Reconnect to catch up.");
      }
    });
  }

  function publish(event: SiteEvent, source?: string) {
    for (const endpoint of connected.current.keys()) {
      if (endpoint !== source) void send(endpoint, event);
    }
  }

  useEffect(() => {
    if (!radio) return;
    const listeners = [
      radio.addListener("onPeerFound", (peer) => {
        if (!active.current) return;
        setPeers((current) => [...current.filter((item) => item.id !== peer.id), peer]);
      }),
      radio.addListener("onPeerLost", ({ id }) => {
        setPeers((current) => current.filter((item) => item.id !== id));
      }),
      radio.addListener("onPairing", (pairing) => {
        if (!active.current) return;
        pairingNames.current.set(pairing.id, pairing.name);
        setPairings((current) => [...current.filter((item) => item.id !== pairing.id), pairing]);
      }),
      radio.addListener("onConnected", ({ id }) => {
        if (!active.current) return;
        const peer = { id, name: pairingNames.current.get(id) ?? "Crew member" };
        pairingNames.current.delete(id);
        connected.current.set(id, peer);
        setCrew([...connected.current.values()]);
        setPairings((current) => current.filter((item) => item.id !== id));
        void (async () => {
          for (const event of log.current.read()) await send(id, event);
        })();
      }),
      radio.addListener("onDisconnected", ({ id, failed }) => {
        pairingNames.current.delete(id);
        connected.current.delete(id);
        setCrew([...connected.current.values()]);
        setPairings((current) => current.filter((item) => item.id !== id));
        if (active.current && failed) setError("The phones did not pair. Try again.");
      }),
      radio.addListener("onTransferFailed", ({ id }) => {
        if (active.current && connected.current.has(id)) {
          setError("An update transfer was interrupted. Reconnect to catch up.");
        }
      }),
      radio.addListener("onUpdate", ({ id, data }) => {
        if (!active.current) return;
        const receivingSession = session.current;
        void (async () => {
          let event: SiteEvent;
          try { event = decodeEvent(data); } catch { return; }
          try {
            if (await log.current.receive(event) && receivingSession === session.current) publish(event, id);
          } catch {
            if (receivingSession === session.current) setError("An incoming update could not be saved.");
          }
        })();
      }),
    ];
    const appState = AppState.addEventListener("change", (state) => {
      if (state === "background" && active.current) stop();
    });
    return () => {
      listeners.forEach((listener) => listener.remove());
      appState.remove();
      session.current += 1;
      active.current = false;
      connected.current.clear();
      pairingNames.current.clear();
      void radio.stop().catch(() => {});
    };
  }, []);

  return {
    supported: Boolean(radio), enabled, starting, peers, pairings, crew, error,
    start, stop, connect, respond, publish,
  };
}
