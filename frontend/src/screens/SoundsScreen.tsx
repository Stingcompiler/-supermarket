import { useCallback, useEffect, useState } from "react";
import { playSound, type SoundInfo } from "../alerts";
import { Button } from "../components/Button";
import { AppShell } from "../components/Shell";
import { InlineError, StatusBadge } from "../components/ui";
import { bytes } from "../format";
import { get, HttpError, post, put } from "../http";
import { t, type MessageKey } from "../i18n";
import { can, useSession } from "../session";
import { LEVEL_TONE } from "../alertText";

interface Asset {
  id: string;
  name: string;
  content_type: string;
  size_bytes: number;
}

const MAX_BYTES = 1024 * 1024;

function toBase64(buf: ArrayBuffer): string {
  let bin = "";
  const view = new Uint8Array(buf);
  for (let i = 0; i < view.length; i += 0x8000) {
    bin += String.fromCharCode(...view.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

export function SoundsScreen() {
  const { user, readOnly } = useSession();
  const editable = !readOnly && can(user, "settings.identity");
  const [levels, setLevels] = useState<SoundInfo[]>([]);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() => {
    get<{ levels: SoundInfo[]; assets: Asset[] }>("/api/sounds/")
      .then((r) => {
        setLevels(r.levels);
        setAssets(r.assets);
      })
      .catch(() => undefined);
  }, []);
  useEffect(load, [load]);

  const update = async (level: string, body: Record<string, unknown>) => {
    setError(null);
    try {
      await put(`/api/sounds/levels/${level}/`, body);
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  const importFile = async (file: File | undefined) => {
    setError(null);
    setNote(null);
    if (!file) return;
    if (file.size > MAX_BYTES) return setError(t("sounds.tooBig"));
    try {
      const data = toBase64(await file.arrayBuffer());
      await post("/api/sounds/import/", { name: file.name, data_base64: data });
      setNote(t("sounds.imported"));
      load();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : String(err));
    }
  };

  return (
    <AppShell title={t("sounds.title")}>
      <p className="hint">{t("sounds.hint")}</p>
      <InlineError message={error} />
      {note && <p role="status">{note}</p>}
      <section className="card">
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t("sounds.level")}</th>
                <th>{t("sounds.sound")}</th>
                <th>{t("sounds.volume")}</th>
                <th>{t("sounds.mute")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {levels.map((l) => (
                <tr key={l.level}>
                  <td>
                    <StatusBadge tone={LEVEL_TONE[l.level]}>
                      {t(`alerts.level.${l.level}` as MessageKey)}
                    </StatusBadge>
                  </td>
                  <td>
                    {editable ? (
                      <select
                        aria-label={`${t("sounds.sound")} ${t(`alerts.level.${l.level}` as MessageKey)}`}
                        value={l.sound_id ?? ""}
                        onChange={(e) => update(l.level, { sound_id: e.target.value || null })}
                      >
                        <option value="">{t("sounds.default")}</option>
                        {assets.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      l.name
                    )}
                    {editable && l.sound_id && (
                      <Button
                        size="sm"
                        variant="text"
                        onClick={() => update(l.level, { sound_id: null })}
                      >
                        {t("sounds.restoreDefault")}
                      </Button>
                    )}
                    {l.fell_back && <p className="hint">{t("sounds.fellBack")}</p>}
                  </td>
                  <td>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      disabled={!editable}
                      aria-label={t("sounds.volume")}
                      defaultValue={l.volume}
                      onPointerUp={(e) =>
                        update(l.level, { volume: Number((e.target as HTMLInputElement).value) })
                      }
                      onKeyUp={(e) =>
                        update(l.level, { volume: Number((e.target as HTMLInputElement).value) })
                      }
                    />
                    <span className="ltr"> {l.volume}%</span>
                  </td>
                  <td>
                    {l.can_mute ? (
                      <input
                        type="checkbox"
                        aria-label={t("sounds.mute")}
                        disabled={!editable}
                        checked={l.muted}
                        onChange={(e) => update(l.level, { muted: e.target.checked })}
                      />
                    ) : (
                      <span className="hint">{t("sounds.critical")}</span>
                    )}
                  </td>
                  <td>
                    <Button size="sm" variant="text" onClick={() => playSound(l)}>
                      {t("sounds.test")}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {editable && (
        <section className="card stack">
          <h2 className="card-title">{t("sounds.import")}</h2>
          <p className="hint">{t("sounds.importHint")}</p>
          <input
            type="file"
            accept=".wav,.ogg,audio/wav,audio/ogg"
            aria-label={t("sounds.import")}
            onChange={(e) => importFile(e.target.files?.[0])}
          />
          {assets.length > 0 && (
            <ul>
              {assets.map((a) => (
                <li key={a.id}>
                  {a.name} <span className="ltr hint">({bytes(a.size_bytes)})</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </AppShell>
  );
}
