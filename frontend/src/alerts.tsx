/** استطلاع التنبيهات وتشغيل الصوت (أمر العمل القسم 8).
 *
 * الخادم يمنح كل تنبيه جديد `announce_seq` مرة واحدة؛ نحتفظ بالمؤشر هنا فلا يتكرر الصوت
 * لحالة مستمرة. عدة تنبيهات جديدة معاً = صوت واحد بأعلى درجة. تعذّر الصوت المخصص → الافتراضي.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { get } from "./http";
import { useSession } from "./session";

export type AlertLevel = "blocking" | "approval" | "follow_up" | "info";

export interface AlertItem {
  id: string;
  rule: string;
  rule_name: string;
  level: AlertLevel;
  title: string;
  detail: Record<string, unknown>;
  subject_id: string;
  first_seen?: string;
  last_seen?: string;
  seen_count?: number;
  active: boolean;
  resolved_at?: string | null;
  resolution?: string;
  resolved_by?: string;
  resolution_note?: string;
  read: boolean;
  from_backup: boolean;
}

export interface SoundInfo {
  level: AlertLevel;
  url: string;
  volume: number;
  muted: boolean;
  can_mute: boolean;
  name: string;
  sound_id: string | null;
  fell_back: boolean;
}

interface Feed {
  reader: boolean;
  cursor: number;
  announce: { count: number; level: AlertLevel; title: string; sound: SoundInfo | null } | null;
  active: number;
  unread: number;
  blocking: AlertItem[];
}

interface AlertsValue {
  unread: number;
  active: number;
  blocking: AlertItem[];
  refresh: () => Promise<void>;
}

const POLL_MS = 20_000;
const Ctx = createContext<AlertsValue>({
  unread: 0,
  active: 0,
  blocking: [],
  refresh: async () => undefined,
});

export function builtinSoundUrl(level: AlertLevel): string {
  return `/api/sounds/builtin/${level}/`;
}

/** يشغّل الصوت مرة؛ إن تعذّر المخصص يشغّل الافتراضي للدرجة. */
export function playSound(sound: Pick<SoundInfo, "url" | "volume" | "level">): void {
  const play = (url: string) => {
    const audio = new Audio(url);
    audio.volume = Math.max(0, Math.min(1, sound.volume / 100));
    return audio.play();
  };
  play(sound.url).catch(() => {
    const fallback = builtinSoundUrl(sound.level);
    if (fallback !== sound.url) play(fallback).catch(() => undefined);
  });
}

export function AlertProvider({ children }: { children: ReactNode }) {
  const { user } = useSession();
  const [state, setState] = useState({ unread: 0, active: 0, blocking: [] as AlertItem[] });
  const cursor = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    const q = cursor.current === null ? "" : `?after=${cursor.current}`;
    try {
      const feed = await get<Feed>(`/api/alerts/feed/${q}`);
      if (feed.announce?.sound) playSound(feed.announce.sound);
      cursor.current = feed.cursor;
      setState({ unread: feed.unread, active: feed.active, blocking: feed.blocking });
    } catch {
      // الاستطلاع لا يعطل الواجهة؛ المحاولة التالية بعد الفترة
    }
  }, []);

  useEffect(() => {
    if (!user) {
      cursor.current = null;
      return;
    }
    void refresh();
    const id = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(id);
  }, [user, refresh]);

  // بلا مستخدم لا تُعرض أرقام جلسة سابقة
  const shown = user ? state : { unread: 0, active: 0, blocking: [] };
  return <Ctx.Provider value={{ ...shown, refresh }}>{children}</Ctx.Provider>;
}

export function useAlerts(): AlertsValue {
  return useContext(Ctx);
}
