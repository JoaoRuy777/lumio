import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, type ReactNode } from "react";
import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigationType } from "react-router";
import { api, LOGOUT_EVENT, session, type Me, type Overview } from "./api";
import { LiveProvider } from "./live";
import { ThemeToggle } from "./theme";
import { Icon, type IconName } from "./components/icons";
import { Logo, LogoMark } from "./components/Logo";
import { Assistant } from "./components/Assistant";
import { CriticalAlerts } from "./components/CriticalAlerts";
import { GlobalSearch } from "./components/GlobalSearch";
import { CollectionBanner } from "./components/CollectionBanner";
import { ToastProvider } from "./toast";
import { AuthPage } from "./pages/AuthPage";
// a tela da ONU traz o Recharts (o maior pedaço do painel): carrega só quando abrir
const OnuPage = lazy(() => import("./pages/OnuPage").then((m) => ({ default: m.OnuPage })));
import { OverviewPage } from "./pages/OverviewPage";
// mapa e modo TV trazem o Leaflet: carregam só quando abrir
const MapPage = lazy(() => import("./pages/MapPage").then((m) => ({ default: m.MapPage })));
const TvPage = lazy(() => import("./pages/TvPage").then((m) => ({ default: m.TvPage })));
import { ResetPasswordPage } from "./pages/ResetPasswordPage";
import { StatusPage } from "./pages/StatusPage";
import { Loading } from "./components/ui";

// cada tela carrega o próprio código quando abre: o primeiro carregamento fica leve
const AlarmsPage = lazy(() => import("./pages/AlarmsPage").then((m) => ({ default: m.AlarmsPage })));
const AccountPage = lazy(() => import("./pages/AccountPage").then((m) => ({ default: m.AccountPage })));
const AlarmPage = lazy(() => import("./pages/AlarmPage").then((m) => ({ default: m.AlarmPage })));
const OltPage = lazy(() => import("./pages/OltPage").then((m) => ({ default: m.OltPage })));
const PonPage = lazy(() => import("./pages/PonPage").then((m) => ({ default: m.PonPage })));
const OltsPage = lazy(() => import("./pages/OltsPage").then((m) => ({ default: m.OltsPage })));
const OnusPage = lazy(() => import("./pages/OnusPage").then((m) => ({ default: m.OnusPage })));
const NotificationsPage = lazy(() => import("./pages/NotificationsPage").then((m) => ({ default: m.NotificationsPage })));
const ManagementPage = lazy(() => import("./pages/ManagementPage").then((m) => ({ default: m.ManagementPage })));
const ManagementIssuePage = lazy(() => import("./pages/ManagementPage").then((m) => ({ default: m.ManagementIssuePage })));
const ReportsPage = lazy(() => import("./pages/ReportsPage").then((m) => ({ default: m.ReportsPage })));
const CustomReportPage = lazy(() => import("./pages/CustomReportPage").then((m) => ({ default: m.CustomReportPage })));
const CustomersPage = lazy(() => import("./pages/CustomersPage").then((m) => ({ default: m.CustomersPage })));
const CtoPage = lazy(() => import("./pages/CtoPage").then((m) => ({ default: m.CtoPage })));
const CtosPage = lazy(() => import("./pages/CtosPage").then((m) => ({ default: m.CtosPage })));
const UsersPage = lazy(() => import("./pages/UsersPage").then((m) => ({ default: m.UsersPage })));
const MaintenancePage = lazy(() => import("./pages/MaintenancePage").then((m) => ({ default: m.MaintenancePage })));
const MessagesPage = lazy(() => import("./pages/MessagesPage").then((m) => ({ default: m.MessagesPage })));
const MigrationPage = lazy(() => import("./pages/MigrationPage").then((m) => ({ default: m.MigrationPage })));
const MigrationsPage = lazy(() => import("./pages/MigrationsPage").then((m) => ({ default: m.MigrationsPage })));
const ScriptsPage = lazy(() => import("./pages/ScriptsPage").then((m) => ({ default: m.ScriptsPage })));
const SignalTrendPage = lazy(() => import("./pages/SignalTrendPage").then((m) => ({ default: m.SignalTrendPage })));
const AuditPage = lazy(() => import("./pages/AuditPage").then((m) => ({ default: m.AuditPage })));

export function App() {
  const [loggedIn, setLoggedIn] = useState(() => session.get() !== null);
  const qc = useQueryClient();

  useEffect(() => {
    // token expirado/inválido em qualquer chamada: volta para o login
    const onLogout = () => {
      setLoggedIn(false);
      qc.clear();
    };
    window.addEventListener(LOGOUT_EVENT, onLogout);
    return () => window.removeEventListener(LOGOUT_EVENT, onLogout);
  }, [qc]);

  // página pública de status do provedor: qualquer pessoa abre, sem login
  const statusSlug = /^\/status\/([^/]+)\/?$/.exec(window.location.pathname)?.[1];
  if (statusSlug) return <StatusPage slug={decodeURIComponent(statusSlug)} />;
  // link do e-mail de "esqueci minha senha": abre logado ou não
  if (window.location.pathname === "/redefinir-senha") return <ResetPasswordPage />;
  if (!loggedIn) return <AuthPage onLogin={() => setLoggedIn(true)} />;
  const logout = () => {
    session.clear();
    qc.clear();
    setLoggedIn(false);
  };
  return (
    <BrowserRouter>
      <AppRoutes onLogout={logout} />
    </BrowserRouter>
  );
}

export function AppRoutes({ onLogout }: { onLogout: () => void }) {
  return (
    <Routes>
      <Route
        path="tv"
        element={
          <Suspense fallback={<Loading />}>
            <MeGate>{(me) => <TvPage me={me} />}</MeGate>
          </Suspense>
        }
      />
      <Route element={<Shell onLogout={onLogout} />}>
        <Route index element={<OverviewPage />} />
        <Route path="olts" element={<MeGate>{(me) => <OltsPage me={me} />}</MeGate>} />
        <Route path="olts/:id" element={<OltPage />} />
        <Route path="pons/:id" element={<PonPage />} />
        <Route path="onus" element={<OnusPage />} />
        <Route
          path="mapa"
          element={
            <Suspense fallback={<Loading rows={6} />}>
              <MapPage />
            </Suspense>
          }
        />
        <Route path="manutencao" element={<MaintenancePage />} />
        <Route path="migracoes" element={<MeGate>{(me) => <MigrationsPage me={me} />}</MeGate>} />
        <Route path="migracoes/:id" element={<MeGate>{(me) => <MigrationPage me={me} />}</MeGate>} />
        <Route path="scripts-olt" element={<MeGate>{(me) => <ScriptsPage me={me} />}</MeGate>} />
        <Route path="auditoria" element={<MeGate>{(me) => <AuditPage me={me} />}</MeGate>} />
        <Route path="clientes" element={<MeGate>{(me) => <CustomersPage me={me} />}</MeGate>} />
        <Route path="ctos" element={<MeGate>{(me) => <CtosPage me={me} />}</MeGate>} />
        <Route path="ctos/:id" element={<MeGate>{(me) => <CtoPage me={me} />}</MeGate>} />
        <Route
          path="onus/:id"
          element={
            <Suspense fallback={<Loading />}>
              <OnuPage />
            </Suspense>
          }
        />
        <Route path="alarms" element={<AlarmsPage />} />
        <Route path="alarms/:id" element={<MeGate>{(me) => <AlarmPage me={me} />}</MeGate>} />
        <Route path="reports" element={<ReportsPage />} />
        <Route path="reports/custom" element={<CustomReportPage />} />
        <Route path="gestao" element={<ManagementPage />} />
        <Route path="gestao/cadastro/:kind" element={<ManagementIssuePage />} />
        <Route path="sinal-piorando" element={<SignalTrendPage />} />
        <Route path="mensagens" element={<MeGate>{(me) => <MessagesPage me={me} />}</MeGate>} />
        <Route path="notifications" element={<MeGate>{(me) => <NotificationsPage me={me} />}</MeGate>} />
        <Route path="users" element={<MeGate>{(me) => <UsersPage me={me} />}</MeGate>} />
        <Route path="conta" element={<MeGate>{(me) => <AccountPage me={me} />}</MeGate>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

function MeGate({ children }: { children: (me: Me) => ReactNode }) {
  const { data, error, refetch, isFetching } = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me") });
  if (data) return <>{children(data)}</>;
  // sem isto, um erro no /auth/me deixava a tela "carregando" para sempre
  if (error)
    return (
      <div role="alert" className="m-6 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
        Não foi possível carregar seus dados ({error.message}).{" "}
        <button className="font-semibold underline" onClick={() => refetch()} disabled={isFetching}>
          Tentar de novo
        </button>
      </div>
    );
  return <Loading />;
}

type NavItem = { to: string; label: string; icon: IconName; end?: boolean; badge?: "alarms"; adminOnly?: boolean };
const NAV: { title: string; items: NavItem[] }[] = [
  {
    title: "Monitoramento",
    items: [
      { to: "/", label: "Visão geral", icon: "overview", end: true },
      { to: "/alarms", label: "Alarmes", icon: "alarms", badge: "alarms" },
      { to: "/mapa", label: "Mapa da rede", icon: "map" },
      { to: "/tv", label: "Modo TV", icon: "tv" },
    ],
  },
  {
    title: "Atendimento",
    items: [
      { to: "/clientes", label: "Clientes", icon: "customers" },
      { to: "/reports", label: "Relatórios", icon: "reports", end: true },
      { to: "/reports/custom", label: "Relatório personalizado", icon: "chart" },
    ],
  },
  {
    title: "Rede",
    items: [
      { to: "/olts", label: "OLTs", icon: "olts" },
      { to: "/onus", label: "ONUs", icon: "onus" },
      { to: "/ctos", label: "CTOs", icon: "cto" },
      { to: "/manutencao", label: "Manutenções", icon: "maintenance" },
      { to: "/migracoes", label: "Migrações", icon: "migration" },
      { to: "/scripts-olt", label: "Scripts de OLT", icon: "terminal" },
    ],
  },
  {
    title: "Gestão",
    items: [
      { to: "/gestao", label: "Indicadores", icon: "chart" },
      { to: "/notifications", label: "Notificações", icon: "notifications" },
      { to: "/mensagens", label: "Ativo", icon: "whatsapp" },
      { to: "/users", label: "Usuários", icon: "users" },
      { to: "/auditoria", label: "Auditoria", icon: "audit", adminOnly: true },
    ],
  },
];

const navClass = ({ isActive }: { isActive: boolean }) =>
  `flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm transition-colors ${
    isActive ? "bg-[#2dd4bf]/15 font-semibold text-white [&_svg]:text-[#2dd4bf]" : "text-side-text hover:bg-white/5 hover:text-white"
  }`;

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

function Shell({ onLogout }: { onLogout: () => void }) {
  const { data: me } = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me") });
  // contador de alarmes no menu, sempre visível
  const { data: ov } = useQuery({ queryKey: ["overview"], queryFn: () => api<Overview>("/overview"), refetchInterval: 30_000 });
  const open = ov?.alarms.total ?? 0;
  // no celular o menu é uma gaveta; fecha ao trocar de página
  const [drawer, setDrawer] = useState(false);
  const location = useLocation();
  useEffect(() => setDrawer(false), [location.pathname]);
  // tela nova começa do topo (sem isso, a OLT clicada no fim da Visão geral abria já rolada para baixo);
  // voltar/avançar do navegador (POP) mantém onde a pessoa estava
  const navType = useNavigationType();
  useEffect(() => {
    if (navType !== "POP") window.scrollTo?.({ top: 0 });
  }, [location.pathname]);
  // contador no título da aba: dá para ver os alarmes estando em outra aba
  useEffect(() => {
    document.title = open > 0 ? `(${open}) Lumio · Monitoramento GPON` : "Lumio · Monitoramento GPON";
  }, [open]);

  return (
    <LiveProvider>
      <ToastProvider>
        <div className="min-h-screen lg:pl-60">
          {drawer && <div className="fixed inset-0 z-30 bg-black/50 lg:hidden" onClick={() => setDrawer(false)} aria-hidden />}
          <aside
            className={`fixed inset-y-0 left-0 z-40 flex w-60 flex-col gap-5 overflow-y-auto bg-side px-3 dark:border-r dark:border-white/10 py-4 transition-transform lg:translate-x-0 ${
              drawer ? "translate-x-0" : "max-lg:invisible max-lg:-translate-x-full"
            }`}
          >
            <div className="flex items-center justify-between px-2">
              <Logo size={30} onDark subtitle={me?.tenant_name} />
              <button
                className="rounded-md p-1 text-side-text hover:bg-white/10 lg:hidden"
                onClick={() => setDrawer(false)}
                aria-label="Fechar menu"
              >
                <Icon name="close" />
              </button>
            </div>
            <nav className="flex flex-col gap-4" aria-label="Principal">
              {NAV.map((group) => (
                <div key={group.title} className="flex flex-col gap-0.5">
                  <span className="px-2.5 pb-1 text-[11px] font-semibold tracking-wider text-side-muted uppercase">{group.title}</span>
                  {group.items
                    .filter((item) => !item.adminOnly || me?.role === "admin")
                    .map((item) => (
                      <NavLink key={item.to} to={item.to} end={item.end} className={navClass}>
                        <Icon name={item.icon} />
                        <span className="flex-1">{item.label}</span>
                        {item.badge === "alarms" && open > 0 && (
                          <span
                            className="rounded-full bg-red-600 px-1.5 py-0.5 text-[11px] leading-none font-bold text-white tabular-nums"
                            aria-label={`${open} abertos`}
                          >
                            {open}
                          </span>
                        )}
                      </NavLink>
                    ))}
                </div>
              ))}
            </nav>
            {me && (
              <div className="mt-auto flex items-center gap-2.5 border-t border-white/10 px-2 pt-4">
                <span
                  className="flex size-8 shrink-0 items-center justify-center rounded-full bg-[#134e4a] text-xs font-semibold text-[#5eead4]"
                  aria-hidden
                >
                  {initials(me.name)}
                </span>
                <NavLink to="/conta" className="flex min-w-0 flex-1 flex-col leading-tight" title="Minha conta">
                  <span className="truncate text-sm font-semibold text-white hover:underline">{me.name}</span>
                  <span className="text-xs text-side-muted">{me.is_owner ? "Dono" : me.role === "admin" ? "Administrador" : "Operador"}</span>
                </NavLink>
                <button
                  className="rounded-md p-1.5 text-side-muted hover:bg-white/10 hover:text-white"
                  onClick={onLogout}
                  aria-label="Sair"
                  title="Sair"
                >
                  <Icon name="logout" className="size-4" />
                </button>
              </div>
            )}
          </aside>

          <header className="sticky top-0 z-20 border-b border-slate-200 bg-surface/95 backdrop-blur">
            <div className="flex items-center gap-3 px-4 py-2.5 lg:px-8">
              <button
                className="-ml-1 rounded-md p-1.5 text-slate-600 hover:bg-slate-100 lg:hidden"
                onClick={() => setDrawer(true)}
                aria-label="Abrir menu"
              >
                <Icon name="menu" className="size-5" />
              </button>
              <span className="lg:hidden">
                <LogoMark size={26} />
              </span>
              <GlobalSearch pages={NAV.flatMap((g) => g.items).filter((i) => !i.adminOnly || me?.role === "admin")} />
              <div className="ml-auto flex items-center gap-3">
                <Assistant />
                <CriticalAlerts />
                <ThemeToggle />
              </div>
            </div>
            <CollectionBanner />
          </header>
          <main className="mx-auto max-w-[1400px] px-4 py-6 lg:px-8 lg:py-8">
            {/* as telas carregam sob demanda: o menu e o topo ficam enquanto o código chega */}
            <Suspense fallback={<Loading rows={6} />}>
              <Outlet />
            </Suspense>
          </main>
        </div>
      </ToastProvider>
    </LiveProvider>
  );
}
