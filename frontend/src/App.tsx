import { Footer } from "./components/Footer";
import { t } from "./i18n";
import { HealthScreen } from "./screens/HealthScreen";

export function App() {
  return (
    <div className="app">
      <header className="app-header">
        <h1 className="app-title">{t("app.title")}</h1>
      </header>
      <main className="app-main">
        <HealthScreen />
      </main>
      <Footer />
    </div>
  );
}
