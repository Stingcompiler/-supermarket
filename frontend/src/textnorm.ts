/** توحيد النص للمطابقة المحلية فقط؛ نظير backend/core/textnorm.py («ارز» يجد «أرز»). */
const LETTERS: Record<string, string> = {
  أ: "ا",
  إ: "ا",
  آ: "ا",
  ٱ: "ا",
  ى: "ي",
  ئ: "ي",
  ؤ: "و",
  ة: "ه",
};

export function normalize(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/\u0640|\p{Mn}/gu, "")
    .replace(/[أإآٱىئؤة]/g, (c) => LETTERS[c])
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660));
}
