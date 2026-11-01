/** اختيار ملف عبر نافذة النظام الأصلية (pywebview)؛ في المتصفح يُكتب المسار يدوياً. */

interface PywebviewApi {
  choose_backup_file?: () => Promise<string | null>;
}

declare global {
  interface Window {
    pywebview?: { api: PywebviewApi };
  }
}

export function hasNativePicker(): boolean {
  return typeof window.pywebview?.api?.choose_backup_file === "function";
}

export async function chooseBackupFile(): Promise<string | null> {
  if (!hasNativePicker()) return null;
  return (await window.pywebview!.api.choose_backup_file!()) ?? null;
}
