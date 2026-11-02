import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AlertProvider } from "./alerts";
import { ConnectionGuard } from "./components/ConnectionGuard";
import { ToastProvider } from "./components/kit";
import { PosterBackground } from "./components/ui";
import { t } from "./i18n";
import { AlertsScreen } from "./screens/AlertsScreen";
import { AuditScreen } from "./screens/AuditScreen";
import { BackupCenter } from "./screens/BackupCenter";
import { ComponentSheet } from "./screens/ComponentSheet";
import { CustomersScreen } from "./screens/CustomersScreen";
import { DashboardScreen } from "./screens/DashboardScreen";
import { DebtReportsScreen } from "./screens/DebtReportsScreen";
import { IdentityScreen } from "./screens/IdentityScreen";
import { ImportScreen } from "./screens/ImportScreen";
import { InventoryScreen } from "./screens/InventoryScreen";
import { LicenseScreen } from "./screens/LicenseScreen";
import { LoginScreen } from "./screens/LoginScreen";
import { PosScreen } from "./screens/pos/PosScreen";
import { OnboardingScreen } from "./screens/OnboardingScreen";
import { PreferencesScreen } from "./screens/PreferencesScreen";
import { ProductDetailScreen } from "./screens/ProductDetailScreen";
import { ProductsScreen } from "./screens/ProductsScreen";
import { PurchaseEditor, PurchasesScreen } from "./screens/PurchasesScreen";
import { ReaderOpenScreen } from "./screens/ReaderOpenScreen";
import { ReportsScreen } from "./screens/ReportsScreen";
import { RepriceScreen } from "./screens/RepriceScreen";
import { SaleDetailScreen, SalesScreen } from "./screens/SalesScreen";
import { RestoreWizard } from "./screens/RestoreWizard";
import { SettingsScreen } from "./screens/SettingsScreen";
import { SetupWizard } from "./screens/SetupWizard";
import { ShiftScreen } from "./screens/ShiftScreen";
import { SoundsScreen } from "./screens/SoundsScreen";
import { StaffScreen } from "./screens/StaffScreen";
import { SupplierScreen } from "./screens/SupplierScreen";
import { UpdateScreen } from "./screens/UpdateScreen";
import { StartScreen } from "./screens/StartScreen";
import { StatementScreen } from "./screens/StatementScreen";
import { SystemScreen } from "./screens/SystemScreen";
import { canSell, SessionProvider, useSession } from "./session";

function AppRoutes() {
  const { status, user, loading, readOnly } = useSession();
  if (loading || !status) {
    return (
      <PosterBackground>
        <p className="poster-sub">{t("common.loading")}</p>
      </PosterBackground>
    );
  }

  if (!status.setup_completed && !readOnly) {
    return (
      <Routes>
        <Route path="/" element={<StartScreen />} />
        <Route path="/setup" element={<SetupWizard />} />
        <Route path="/reader/open" element={<ReaderOpenScreen />} />
        <Route path="/restore" element={<RestoreWizard />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    );
  }

  if (!user) {
    return (
      <Routes>
        <Route path="/login" element={<LoginScreen />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }

  const home = !readOnly && user.role === "cashier" ? "/pos" : "/dashboard";
  return (
    <Routes>
      <Route path="/dashboard" element={<DashboardScreen />} />
      {!readOnly && canSell(user) && <Route path="/pos" element={<PosScreen />} />}
      <Route path="/sales" element={<SalesScreen />} />
      <Route path="/sales/:id" element={<SaleDetailScreen />} />
      <Route path="/reports/debts" element={<DebtReportsScreen />} />
      <Route path="/reports" element={<ReportsScreen />} />
      <Route path="/reports/:code" element={<ReportsScreen />} />
      <Route path="/customers" element={<CustomersScreen />} />
      <Route path="/customers/:id" element={<StatementScreen />} />
      <Route path="/products" element={<ProductsScreen />} />
      <Route path="/products/import" element={<ImportScreen />} />
      <Route path="/products/:id" element={<ProductDetailScreen />} />
      <Route path="/shift" element={<ShiftScreen />} />
      <Route path="/backup" element={<BackupCenter />} />
      <Route path="/system" element={<SystemScreen />} />
      <Route path="/staff" element={<StaffScreen />} />
      <Route path="/purchases" element={<PurchasesScreen />} />
      <Route path="/purchases/:id" element={<PurchaseEditor />} />
      <Route path="/suppliers/:id" element={<SupplierScreen />} />
      <Route path="/inventory" element={<InventoryScreen />} />
      <Route path="/reprice" element={<RepriceScreen />} />
      <Route path="/audit" element={<AuditScreen />} />
      <Route path="/alerts" element={<AlertsScreen />} />
      <Route path="/settings" element={<SettingsScreen />} />
      <Route path="/settings/sounds" element={<SoundsScreen />} />
      <Route path="/settings/preferences" element={<PreferencesScreen />} />
      <Route path="/settings/identity" element={<IdentityScreen />} />
      <Route path="/settings/license" element={<LicenseScreen />} />
      <Route path="/settings/update" element={<UpdateScreen />} />
      <Route path="/design/components" element={<ComponentSheet />} />
      <Route path="/setup/next" element={<OnboardingScreen />} />
      {!readOnly && <Route path="/reader/open" element={<ReaderOpenScreen />} />}
      {!readOnly && <Route path="/restore" element={<RestoreWizard />} />}
      <Route path="*" element={<Navigate to={home} replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <AlertProvider>
          <ToastProvider>
            <ConnectionGuard>
              <AppRoutes />
            </ConnectionGuard>
          </ToastProvider>
        </AlertProvider>
      </SessionProvider>
    </BrowserRouter>
  );
}
