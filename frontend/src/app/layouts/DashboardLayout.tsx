import { Outlet, useLocation } from "react-router";
import { Header } from "@/components/layout/Header";
import { MobileNavigation } from "@/components/layout/MobileNavigation";
import { Sidebar } from "@/components/layout/Sidebar";

export function DashboardLayout() {
  const isAssistant = useLocation().pathname === "/assistant";

  return (
    <div
      className={
        isAssistant
          ? "flex h-dvh min-h-0 flex-col overflow-hidden bg-background text-foreground"
          : "min-h-svh bg-background text-foreground"
      }
    >
      <a
        href="#main-content"
        className="sr-only fixed top-3 left-3 z-50 rounded-lg bg-card px-4 py-3 text-sm text-foreground shadow-panel focus:not-sr-only"
      >
        Skip to content
      </a>
      <Sidebar />
      <div
        className={`min-w-0 p-3 pb-[calc(5rem+env(safe-area-inset-bottom))] sm:p-5 sm:pb-[calc(10rem+env(safe-area-inset-bottom))] lg:ml-62 lg:p-4 lg:pl-5 ${isAssistant ? "flex min-h-0 flex-1 flex-col overflow-hidden" : ""}`}
      >
        <div className={isAssistant ? "shrink-0" : undefined}>
          <Header />
        </div>
        <main
          id="main-content"
          tabIndex={-1}
          className={
            isAssistant
              ? "mt-4 flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
              : "mt-4 min-w-0 rounded-xl py-3 sm:py-4 lg:pt-1"
          }
        >
          <Outlet />
        </main>
      </div>
      <MobileNavigation />
    </div>
  );
}
