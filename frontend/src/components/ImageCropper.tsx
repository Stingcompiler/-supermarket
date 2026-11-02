/** قص صورة الهوية قبل رفعها (وثيقة التصميم 11: «معاينة حية + قص صورة»). كله في المتصفح؛
 * الخادم يستقبل الصورة المقصوصة ويفحص نوعها كالعادة. */
import { useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { Button } from "./Button";
import { Dialog } from "./ui";

export interface CropRect {
  sx: number;
  sy: number;
  sw: number;
  sh: number;
}

/** مستطيل المصدر لقص بنسبة `aspect`: يغطي الإطار، يكبّر بـzoom≥1، ويُزاح بـx,y ∈ [-1, 1]. */
export function cropRect(
  imgW: number,
  imgH: number,
  aspect: number,
  zoom: number,
  x: number,
  y: number,
): CropRect {
  const z = Math.max(1, zoom);
  let sw = imgW;
  let sh = imgW / aspect;
  if (sh > imgH) {
    sh = imgH;
    sw = imgH * aspect;
  }
  sw /= z;
  sh /= z;
  const clamp = (v: number) => Math.max(-1, Math.min(1, v));
  const sx = ((imgW - sw) / 2) * (1 + clamp(x));
  const sy = ((imgH - sh) / 2) * (1 + clamp(y));
  return { sx, sy, sw, sh };
}

export function ImageCropper(props: {
  file: File;
  aspect: number; // عرض/ارتفاع
  outWidth: number;
  mime: "image/png" | "image/jpeg";
  title: string;
  onCancel: () => void;
  onDone: (base64: string) => void;
}) {
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [zoom, setZoom] = useState(1);
  const [x, setX] = useState(0);
  const [y, setY] = useState(0);
  const canvas = useRef<HTMLCanvasElement>(null);
  const outH = Math.round(props.outWidth / props.aspect);

  useEffect(() => {
    const url = URL.createObjectURL(props.file);
    const image = new Image();
    image.onload = () => setImg(image);
    image.src = url;
    return () => URL.revokeObjectURL(url);
  }, [props.file]);

  useEffect(() => {
    const c = canvas.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx || !img) return;
    const r = cropRect(img.naturalWidth, img.naturalHeight, props.aspect, zoom, x, y);
    ctx.clearRect(0, 0, c.width, c.height);
    ctx.drawImage(img, r.sx, r.sy, r.sw, r.sh, 0, 0, c.width, c.height);
  }, [img, zoom, x, y, props.aspect]);

  const done = () => {
    const c = canvas.current;
    if (!c) return;
    const data = c.toDataURL(props.mime, 0.88);
    props.onDone(data.slice(data.indexOf(",") + 1));
  };

  return (
    <Dialog
      title={props.title}
      onClose={props.onCancel}
      wide
      footer={
        <div className="row-end">
          <Button variant="text" onClick={props.onCancel}>
            {t("common.cancel")}
          </Button>
          <Button variant="primary" disabled={!img} onClick={done}>
            {t("identity.cropSave")}
          </Button>
        </div>
      }
    >
      <canvas
        ref={canvas}
        className="crop-canvas"
        width={props.outWidth}
        height={outH}
        aria-label={t("identity.preview")}
      />
      {(
        [
          ["identity.cropZoom", zoom, setZoom, 1, 3, 0.05],
          ["identity.cropX", x, setX, -1, 1, 0.02],
          ["identity.cropY", y, setY, -1, 1, 0.02],
        ] as const
      ).map(([label, value, set, min, max, step]) => (
        <label key={label} className="field">
          <span className="field-label">{t(label)}</span>
          <input
            type="range"
            min={min}
            max={max}
            step={step}
            value={value}
            onChange={(e) => set(Number(e.target.value))}
          />
        </label>
      ))}
    </Dialog>
  );
}
