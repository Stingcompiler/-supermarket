from django.urls import path

from . import views_auth as A
from . import views_backup as B
from . import views_catalog as C
from . import views_import as I
from . import views_store as S

urlpatterns = [
    path("status/", A.StatusView.as_view()),
    path("setup/start/", A.SetupStartView.as_view()),
    path("setup/finish/", A.SetupFinishView.as_view()),
    path("auth/users/", A.UsersForLoginView.as_view()),
    path("auth/login/", A.LoginView.as_view()),
    path("auth/logout/", A.LogoutView.as_view()),
    path("auth/me/", A.MeView.as_view()),
    path("auth/pin/", A.MyPinView.as_view()),
    path("staff/", A.StaffView.as_view()),
    path("staff/<uuid:pk>/", A.StaffDetailView.as_view()),
    path("permissions/", A.PermissionMatrixView.as_view()),
    path("products/", S.ProductsView.as_view()),
    path("products/barcode/<str:code>/", S.ProductByBarcodeView.as_view()),
    path("products/<uuid:pk>/", C.ProductDetailView.as_view()),
    path("products/<uuid:pk>/units/", C.ProductUnitsView.as_view()),
    path("products/<uuid:pk>/units/<uuid:unit_id>/", C.ProductUnitDetailView.as_view()),
    path("products/<uuid:pk>/barcodes/", C.BarcodesView.as_view()),
    path("categories/", C.CategoriesView.as_view()),
    path("import/products/template/", I.ImportTemplateView.as_view()),
    path("import/products/preview/", I.ImportPreviewView.as_view()),
    path("import/products/commit/", I.ImportCommitView.as_view()),
    path("settings/scale/", C.ScaleSettingsView.as_view()),
    path("customers/", S.CustomersView.as_view()),
    path("customers/<uuid:pk>/", S.CustomerDetailView.as_view()),
    path("customers/<uuid:pk>/statement/", S.CustomerStatementView.as_view()),
    path("customers/<uuid:pk>/receipts/", S.CustomerReceiptsView.as_view()),
    path("bank-payments/", S.BankPaymentsView.as_view()),
    path("bank-payments/<uuid:pk>/decision/", S.BankDecisionView.as_view()),
    path("shift/current/", S.CurrentShiftView.as_view()),
    path("shift/open/", S.OpenShiftView.as_view()),
    path("shift/<uuid:pk>/", S.ShiftDetailView.as_view()),
    path("shift/<uuid:pk>/close/", S.CloseShiftView.as_view()),
    path("sales/", S.SalesView.as_view()),
    path("sales/<uuid:pk>/", S.SaleDetailView.as_view()),
    path("sales/<uuid:pk>/print/", S.SalePrintView.as_view()),
    path("settings/printer/", S.PrinterSettingsView.as_view()),
    path("dashboard/", S.DashboardView.as_view()),
    path("backup/status/", B.BackupStatusView.as_view()),
    path("backup/destinations/", B.DestinationsView.as_view()),
    path("backup/create/", B.CreateBackupView.as_view()),
    path("backup/inspect/", B.InspectView.as_view()),
    path("restore/", B.RestoreView.as_view()),
    path("reader/open/", B.ReaderOpenView.as_view()),
    path("reader/exit/", B.ReaderExitView.as_view()),
]
