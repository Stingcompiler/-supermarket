/** عرض فقط: الأرقام غربية دائماً؛ المبالغ أعداد صحيحة بالجنيه. لا حساب نهائي هنا. */

const nf = new Intl.NumberFormat("en-US");

export function money(amount: number): string {
  return nf.format(amount);
}

export function qty(milli: number): string {
  const whole = Math.trunc(milli / 1000);
  const frac = Math.abs(milli % 1000);
  if (frac === 0) return nf.format(whole);
  return `${nf.format(whole)}.${String(frac).padStart(3, "0").replace(/0+$/, "")}`;
}

export function dateTime(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function dateOnly(iso: string): string {
  return dateTime(iso).slice(0, 10);
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

/** يحوّل ما يكتبه الإنسان (أرقام غربية أو شرقية، فواصل) إلى عدد صحيح أو null. */
export function parseAmount(text: string): number | null {
  const western = text
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d)))
    .replace(/[,\s،]/g, "");
  if (!/^\d+$/.test(western)) return null;
  return Number(western);
}

/** كمية بثلاث خانات على الأكثر → milli. */
export function parseQtyMilli(text: string): number | null {
  const western = text
    .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[,٫]/g, ".");
  if (!/^\d+(\.\d{1,3})?$/.test(western)) return null;
  const [w, f = ""] = western.split(".");
  return Number(w) * 1000 + Number(f.padEnd(3, "0"));
}
