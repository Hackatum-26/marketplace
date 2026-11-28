import AsyncStorage from "@react-native-async-storage/async-storage";
import Feather from "@expo/vector-icons/Feather";
import { Inter_400Regular } from "@expo-google-fonts/inter/400Regular";
import { Inter_500Medium } from "@expo-google-fonts/inter/500Medium";
import { Inter_600SemiBold } from "@expo-google-fonts/inter/600SemiBold";
import { Inter_700Bold } from "@expo-google-fonts/inter/700Bold";
import { CameraView, useCameraPermissions, type BarcodeScanningResult } from "expo-camera";
import { randomUUID } from "expo-crypto";
import { useFonts } from "expo-font";
import { StatusBar } from "expo-status-bar";
import qrcode from "qrcode-generator";
import { useEffect, useMemo, useRef, useState, type ComponentProps } from "react";
import {
  ActivityIndicator,
  BackHandler,
  Linking,
  Pressable,
  ScrollView,
  Text,
  TextInput,
  View,
  useWindowDimensions,
} from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import {
  addEvent,
  bricksOnSite,
  decodeEvent,
  encodeEvent,
  MAX_AUTHOR,
  MAX_DELIVERY,
  MAX_NOTE,
  SITE_ID,
  TARGET_BRICKS,
  type SiteEvent,
} from "./site";
import { useNearbySync } from "./nearby";
import { colors, s } from "./styles";
import { createWriteQueue } from "./writeQueue";

const storageKey = `doel.site.log.v1:${SITE_ID}`;
const number = new Intl.NumberFormat("en-IN");
const showNumber = (value: number) => number.format(value);

type Screen = "site" | "compose" | "share" | "scan" | "nearby";
type Kind = SiteEvent["kind"];
type Icon = ComponentProps<typeof Feather>["name"];

const kinds: Record<Kind, { label: string; icon: Icon }> = {
  delivery: { label: "Delivery", icon: "package" },
  task: { label: "Task", icon: "check-square" },
  note: { label: "Note", icon: "message-square" },
};

function titleFor(event: SiteEvent) {
  return event.kind === "delivery" ? `${showNumber(event.value)} bricks delivered` : event.value;
}

function timestampFor(value: number) {
  return new Date(value).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export default function App() {
  const [fontsReady, fontError] = useFonts({
    Inter_400Regular,
    Inter_500Medium,
    Inter_600SemiBold,
    Inter_700Bold,
  });
  return (
    <SafeAreaProvider>
      <StatusBar style="dark" />
      <SafeAreaView style={s.safe}>
        {fontsReady || fontError ? <Site /> : <ActivityIndicator style={s.loader} color={colors.green} />}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

function Site() {
  const [screen, setScreen] = useState<Screen>("site");
  const [events, setEvents] = useState<SiteEvent[] | null>(null);
  const [shared, setShared] = useState<SiteEvent | null>(null);
  const [kind, setKind] = useState<Kind>("delivery");
  const [value, setValue] = useState("");
  const [author, setAuthor] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const saved = useRef<SiteEvent[] | null>(null);
  const saving = useRef(false);
  const enqueueWrite = useMemo(() => createWriteQueue(), []);
  const [phoneName] = useState(() => `Doel ${randomUUID().slice(0, 4).toUpperCase()}`);
  const nearby = useNearbySync({
    read: () => saved.current ?? [],
    async receive(event) {
      const result = await persist(event);
      if (result === "saved") setNotice(`Update received from ${event.author}.`);
      return result === "saved";
    },
  });

  async function load() {
    setError("");
    try {
      const raw = await AsyncStorage.getItem(storageKey);
      const entries: SiteEvent[] = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(entries)) throw new Error("Invalid site log");
      saved.current = entries;
      setEvents(entries);
    } catch {
      setError("The site log couldn’t be opened.");
    }
  }

  useEffect(() => { void load(); }, []);

  useEffect(() => {
    if (screen === "site") return;
    const subscription = BackHandler.addEventListener("hardwareBackPress", () => {
      setError("");
      setScreen("site");
      return true;
    });
    return () => subscription.remove();
  }, [screen]);

  function persist(event: SiteEvent) {
    return enqueueWrite(async () => {
      if (!saved.current) throw new Error("The site log isn’t ready.");
      const next = addEvent(saved.current, event);
      if (next === saved.current) return "duplicate";

      await AsyncStorage.setItem(storageKey, JSON.stringify(next));
      saved.current = next;
      setEvents(next);
      return "saved";
    });
  }

  function go(next: Screen) {
    setError("");
    setScreen(next);
  }

  function openCompose() {
    setKind("delivery");
    setValue("");
    go("compose");
  }

  function share(event: SiteEvent) {
    setShared(event);
    go("share");
  }

  async function saveUpdate() {
    if (saving.current) return;
    setError("");
    const base = { id: randomUUID(), author: author.trim() || "Crew member", timestamp: Date.now() };
    let event: SiteEvent;
    if (kind === "delivery") {
      const amount = Number(value);
      if (!/^\d+$/.test(value.trim()) || !Number.isSafeInteger(amount) || amount < 1 || amount > MAX_DELIVERY) {
        setError(`Enter a whole number from 1 to ${showNumber(MAX_DELIVERY)}.`);
        return;
      }
      event = { ...base, kind, value: amount };
    } else {
      const note = value.trim();
      if (!note || note.length > MAX_NOTE) {
        setError(`Enter an update of up to ${MAX_NOTE} characters.`);
        return;
      }
      event = { ...base, kind, value: note };
    }

    saving.current = true;
    setBusy(true);
    try {
      await persist(event);
      nearby.publish(event);
      setNotice("Update saved on this device.");
      go("site");
    } catch {
      setError("The update couldn’t be saved. Try again.");
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }

  async function receive(raw: string) {
    const event = decodeEvent(raw);
    const result = await persist(event);
    if (result === "saved") nearby.publish(event);
    setNotice(result === "duplicate" ? "This update was already in the log." : `Update received from ${event.author}.`);
    go("site");
  }

  if (events === null) {
    return (
      <View style={s.loader}>
        {error ? (
          <>
            <Text style={s.body}>{error}</Text>
            <Button title="Try again" icon="refresh-cw" onPress={() => void load()} />
          </>
        ) : <ActivityIndicator color={colors.green} />}
      </View>
    );
  }

  if (screen === "compose") {
    return (
      <Page>
        <Back onPress={() => go("site")} />
        <Text accessibilityRole="header" style={s.pageTitle}>Add update</Text>
        <View style={s.segments}>
          {(Object.keys(kinds) as Kind[]).map((choice) => (
            <Pressable
              key={choice}
              accessibilityRole="button"
              accessibilityState={{ selected: choice === kind }}
              onPress={() => { setKind(choice); setValue(""); setError(""); }}
              style={[s.segment, kind === choice && s.segmentActive]}
            >
              <Feather name={kinds[choice].icon} size={17} color={colors.green} />
              <Text style={s.segmentText}>{kinds[choice].label}</Text>
            </Pressable>
          ))}
        </View>
        <View style={s.form}>
          <Text style={s.label}>Your name</Text>
          <TextInput
            accessibilityLabel="Your name"
            placeholder="Crew member"
            placeholderTextColor={colors.muted}
            value={author}
            onChangeText={setAuthor}
            maxLength={MAX_AUTHOR}
            style={s.input}
          />
          <Text style={s.label}>{kind === "delivery" ? "Bricks delivered" : "Update"}</Text>
          <TextInput
            accessibilityLabel={kind === "delivery" ? "Bricks delivered" : "Update"}
            inputMode={kind === "delivery" ? "numeric" : "text"}
            multiline={kind !== "delivery"}
            maxLength={kind === "delivery" ? 6 : MAX_NOTE}
            placeholder={kind === "delivery" ? "e.g. 350" : "What should the crew know?"}
            placeholderTextColor={colors.muted}
            value={value}
            onChangeText={setValue}
            style={[s.input, kind !== "delivery" && s.multiline]}
          />
          {error ? <Text accessibilityLiveRegion="polite" style={s.error}>{error}</Text> : null}
          <Button title={busy ? "Saving…" : "Save update"} icon="check" onPress={() => void saveUpdate()} disabled={busy} />
        </View>
      </Page>
    );
  }

  if (screen === "share" && shared) {
    return (
      <Page>
        <Back onPress={() => go("site")} />
        <Text accessibilityRole="header" style={s.pageTitle}>Share update</Text>
        <Text style={s.subheading}>Ask a crew member to scan this code in Doel Site.</Text>
        <View style={s.qrPanel}>
          <Qr event={shared} />
          <Text style={s.eventTitle}>{titleFor(shared)}</Text>
          <Text style={s.metadata}>{shared.author}</Text>
        </View>
        <Button title="Done" icon="check" onPress={() => go("site")} />
      </Page>
    );
  }

  if (screen === "scan") {
    return <Scanner onBack={() => go("site")} onUpdate={receive} />;
  }

  if (screen === "nearby") {
    const candidates = nearby.peers.filter((peer) =>
      !nearby.crew.some((member) => member.id === peer.id) &&
      !nearby.pairings.some((pairing) => pairing.id === peer.id),
    );

    return (
      <Page>
        <Back onPress={() => go("site")} />
        <Text accessibilityRole="header" style={s.pageTitle}>Nearby sync</Text>
        <Text style={s.subheading}>
          {nearby.supported
            ? `This phone is ${phoneName}. Turn on Bluetooth and Wi-Fi and open Doel on both phones.`
            : "Nearby sync is available in the Android build. You can share updates by QR on this device."}
        </Text>
        <View style={s.nearbyActions}>
          {nearby.supported && (
            <Button
              title={nearby.enabled ? "Stop nearby sync" : nearby.starting ? "Starting…" : "Start nearby sync"}
              icon={nearby.enabled ? "stop-circle" : "radio"}
              disabled={nearby.starting}
              onPress={() => nearby.enabled ? nearby.stop() : void nearby.start(phoneName)}
            />
          )}
          <Button title="Scan QR update" icon="camera" secondary onPress={() => go("scan")} />
        </View>
        {nearby.error ? <Text accessibilityLiveRegion="polite" style={s.error}>{nearby.error}</Text> : null}
        {nearby.pairings.map((pairing) => (
          <View key={pairing.id} style={s.pairing}>
            <Text style={s.eventTitle}>Pair with {pairing.name}</Text>
            <Text style={s.subheading}>Confirm only if both phones show this code.</Text>
            <Text style={s.pairCode} accessibilityLabel={pairing.code.split("").join(" ")}>{pairing.code}</Text>
            <View style={s.actionRow}>
              <Button title="Codes match" icon="check" flexible onPress={() => void nearby.respond(pairing, true)} />
              <Button title="Decline" icon="x" secondary flexible onPress={() => void nearby.respond(pairing, false)} />
            </View>
          </View>
        ))}
        {nearby.enabled && (
          <View style={s.log}>
            <Text accessibilityRole="header" style={s.sectionTitle}>Crew nearby</Text>
            {!candidates.length && !nearby.crew.length && !nearby.pairings.length ? (
              <Text style={s.empty}>Looking for phones with Nearby Sync open…</Text>
            ) : null}
            {nearby.crew.map((peer) => (
              <View key={peer.id} style={s.nearbyRow}>
                <Text style={s.eventTitle}>{peer.name}</Text>
                <Text style={s.localText}>Connected</Text>
              </View>
            ))}
            {candidates.map((peer) => (
              <View key={peer.id} style={s.nearbyRow}>
                <Text style={s.eventTitle}>{peer.name}</Text>
                <Button title="Connect" icon="link" secondary onPress={() => void nearby.connect(peer)} />
              </View>
            ))}
          </View>
        )}
      </Page>
    );
  }

  const onSite = bricksOnSite(events);
  const percent = Math.min(onSite / TARGET_BRICKS, 1);
  const remaining = Math.max(0, TARGET_BRICKS - onSite);
  const activity = [...events].sort((first, second) => second.timestamp - first.timestamp);

  return (
    <Page>
      <View style={s.top}>
        <View style={s.brand}>
          <View style={s.mark}><Feather name="layers" color={colors.white} size={18} /></View>
          <Text style={s.brandText}>Doel Site</Text>
        </View>
        <View style={s.localPill}>
          <Feather name={nearby.enabled ? "radio" : "smartphone"} size={14} color={colors.green} />
          <Text style={s.localText}>{nearby.enabled ? `Nearby · ${nearby.crew.length}` : "On device"}</Text>
        </View>
      </View>
      <View style={s.project}>
        <Text accessibilityRole="header" style={s.projectTitle}>One-room home</Text>
        <View style={s.location}><Feather name="map-pin" color={colors.muted} size={15} /><Text style={s.subheading}>Mumbai, India</Text></View>
      </View>
      <View style={s.inventory}>
        <View style={s.inventoryTop}>
          <Text style={s.inventoryLabel}>Bricks on site</Text>
          <Feather name="box" color={colors.lime} size={21} />
        </View>
        <Text style={s.inventoryNumber}>{showNumber(onSite)}</Text>
        <View
          accessible
          accessibilityRole="progressbar"
          accessibilityValue={{ min: 0, max: TARGET_BRICKS, now: Math.min(onSite, TARGET_BRICKS) }}
          style={s.progress}
        >
          <View style={[s.progressFill, { width: `${percent * 100}%` }]} />
        </View>
        <View style={s.inventoryFoot}>
          <Text style={s.inventoryMeta}>{showNumber(TARGET_BRICKS)} needed</Text>
          <Text style={s.inventoryMeta}>{remaining ? `${showNumber(remaining)} short` : "Materials ready"}</Text>
        </View>
      </View>
      <View style={s.task}>
        <View style={s.taskIcon}><Feather name="tool" color={colors.green} size={17} /></View>
        <View style={s.taskText}>
          <Text style={s.eventTitle}>Build masonry walls</Text>
          <Text style={s.metadata}>{remaining ? "Waiting for bricks" : "All bricks are on site"}</Text>
        </View>
        <View style={[s.status, remaining ? s.blocked : s.ready]}>
          <Text style={[s.statusText, !remaining && s.readyText]}>{remaining ? "Blocked" : "Ready"}</Text>
        </View>
      </View>
      <View style={s.actionRow}>
        <Button title="Add update" icon="plus" onPress={openCompose} flexible />
        <Button title="Nearby sync" icon="radio" onPress={() => go("nearby")} secondary flexible />
      </View>
      {notice ? <Text accessibilityLiveRegion="polite" style={s.notice}>{notice}</Text> : null}
      <View style={s.log}>
        <Text accessibilityRole="header" style={s.sectionTitle}>Site log</Text>
        {activity.length ? activity.map((event) => (
          <Pressable
            key={event.id}
            accessibilityRole="button"
            accessibilityLabel={`Share update: ${titleFor(event)}`}
            onPress={() => share(event)}
            style={({ pressed }) => [s.event, pressed && s.pressed]}
          >
            <View style={s.eventIcon}><Feather name={kinds[event.kind].icon} size={18} color={colors.green} /></View>
            <View style={s.eventCopy}>
              <Text style={s.eventTitle}>{titleFor(event)}</Text>
              <Text style={s.metadata}>{event.author} · {timestampFor(event.timestamp)}</Text>
            </View>
            <Feather name="share-2" size={19} color={colors.green} />
          </Pressable>
        )) : (
          <Text style={s.empty}>Deliveries, notes and task updates appear here. Tap an update to share it with the crew.</Text>
        )}
      </View>
    </Page>
  );
}

function Page({ children }: { children: React.ReactNode }) {
  return <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.page}>{children}</ScrollView>;
}

function Back({ onPress }: { onPress: () => void }) {
  return (
    <Pressable accessibilityRole="button" accessibilityLabel="Back to site" onPress={onPress} style={s.back}>
      <Feather name="arrow-left" size={22} color={colors.green} />
    </Pressable>
  );
}

function Button({ title, icon, onPress, disabled, secondary, flexible }: {
  title: string; icon: Icon; onPress: () => void; disabled?: boolean; secondary?: boolean; flexible?: boolean;
}) {
  const color = secondary ? colors.green : colors.white;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        s.button, secondary && s.secondary, flexible && s.flexible, (pressed || disabled) && s.pressed,
      ]}
    >
      <Feather name={icon} size={18} color={color} />
      <Text style={[s.buttonText, { color }]}>{title}</Text>
    </Pressable>
  );
}

function Qr({ event }: { event: SiteEvent }) {
  const { width } = useWindowDimensions();
  const { size, runs } = useMemo(() => {
    const symbol = qrcode(0, "M");
    symbol.addData(encodeEvent(event), "Byte");
    symbol.make();
    const size = symbol.getModuleCount();
    const runs: { row: number; start: number; length: number }[] = [];

    for (let row = 0; row < size; row += 1) {
      let start = 0;
      while (start < size) {
        if (!symbol.isDark(row, start)) { start += 1; continue; }
        let end = start + 1;
        while (end < size && symbol.isDark(row, end)) end += 1;
        runs.push({ row, start, length: end - start });
        start = end;
      }
    }
    return { size, runs };
  }, [event]);

  // Whole-pixel modules and four quiet modules on every edge aid camera reads.
  const unit = Math.max(1, Math.floor(Math.min(300, width - 76) / (size + 8)));
  const side = (size + 8) * unit;
  return (
    <View accessible accessibilityLabel="QR code for this update" style={[s.qr, { width: side, height: side }]}>
      {runs.map(({ row, start, length }) => (
        <View key={`${row}-${start}`} style={[
          s.qrRun,
          { top: (row + 4) * unit, left: (start + 4) * unit, width: length * unit, height: unit },
        ]} />
      ))}
    </View>
  );
}

function Scanner({ onBack, onUpdate }: { onBack: () => void; onUpdate: (text: string) => Promise<void> }) {
  const [permission, requestPermission] = useCameraPermissions();
  const [error, setError] = useState("");
  const scanning = useRef(false);

  async function scan(result: BarcodeScanningResult) {
    if (scanning.current) return;
    scanning.current = true;
    try {
      await onUpdate(result.data);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The update couldn’t be received.");
    }
  }

  return (
    <Page>
      <Back onPress={onBack} />
      <Text accessibilityRole="header" style={s.pageTitle}>Scan update</Text>
      <Text style={s.subheading}>Point your camera at a crew member’s Doel code.</Text>
      {permission?.granted ? (
        <>
          <View style={s.camera}>
            <CameraView
              style={s.cameraView}
              facing="back"
              barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
              onBarcodeScanned={error ? undefined : (result) => void scan(result)}
              onMountError={() => setError("The camera couldn’t start.")}
            />
            <View pointerEvents="none" style={s.guide} />
          </View>
          {error ? (
            <>
              <Text accessibilityLiveRegion="polite" style={s.error}>{error}</Text>
              <Button title="Scan again" icon="refresh-cw" onPress={() => { scanning.current = false; setError(""); }} />
            </>
          ) : null}
        </>
      ) : (
        <View style={s.permission}>
          <Feather name="camera" color={colors.green} size={28} />
          <Text style={s.body}>{permission && !permission.canAskAgain ? "Allow camera access in your device settings." : "Camera access is needed to read the code."}</Text>
          {permission && (
            <Button
              title={permission.canAskAgain ? "Enable camera" : "Open settings"}
              icon={permission.canAskAgain ? "camera" : "settings"}
              onPress={() => {
                const action = permission.canAskAgain ? requestPermission() : Linking.openSettings();
                void action.catch(() => setError("Camera access is unavailable."));
              }}
            />
          )}
          {error ? <Text accessibilityLiveRegion="polite" style={s.error}>{error}</Text> : null}
        </View>
      )}
    </Page>
  );
}
