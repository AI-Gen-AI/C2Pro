'use client';

import { Bell, LogOut, Menu } from 'lucide-react';
import { useClerk, useUser } from '@clerk/nextjs';
import { usePathname } from 'next/navigation';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { ThemeToggle } from '@/components/layout/ThemeToggle';
import {
  useAppModeStore,
  selectIsDemoMode,
  isExplicitDemoRoute,
} from '@/stores/app-mode';
import { useSidebarStore } from '@/stores/sidebar';

interface AppHeaderProps {
  title?: string;
  breadcrumb?: string[];
}

export function AppHeader({ title, breadcrumb }: AppHeaderProps) {
  const { signOut } = useClerk();
  const { user } = useUser();
  const pathname = usePathname();
  const sectionTitle = title ?? (/^\/projects\/[^/]+\/review(?:\/|$)/.test(pathname ?? '') ? 'Revisión' : 'Dashboard');
  const { toggle } = useSidebarStore();
  
  const demoEnvironmentEnabled = useAppModeStore(
    (state) => state.demoEnvironmentEnabled,
  );
  const isDemoInStore = useAppModeStore(selectIsDemoMode);
  const isDemoMode = demoEnvironmentEnabled && (isDemoInStore || isExplicitDemoRoute(pathname));

  const handleSignOut = () => {
    signOut({ redirectUrl: '/sign-in' });
  };

  const userInitials = user?.firstName && user?.lastName
    ? `${user.firstName[0]}${user.lastName[0]}`
    : user?.emailAddresses?.[0]?.emailAddress?.substring(0, 2).toUpperCase() || 'U';

  const userName = user?.fullName || user?.emailAddresses?.[0]?.emailAddress || 'User';
  const userEmail = user?.emailAddresses?.[0]?.emailAddress || '';
  const notificationCount = 0;

  return (
    <header className="sticky top-0 z-50 flex h-14 items-center justify-between border-b bg-card px-6">
      {/* Left: Menu Toggle (Mobile) + Breadcrumb / Title */}
      <div className="flex items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          className="md:hidden"
          onClick={toggle}
          aria-label="Abrir o cerrar el menú"
        >
          <Menu className="h-5 w-5" />
        </Button>

        {breadcrumb && breadcrumb.length > 0 ? (
          <nav className="flex items-center gap-2 text-sm" aria-label="Ruta de navegación">
            {breadcrumb.map((item, index) => (
              <span key={index} className="flex items-center gap-2">
                {index > 0 && <span className="text-muted-foreground">/</span>}
                <span
                  className={
                    index === breadcrumb.length - 1
                      ? 'font-medium text-foreground'
                      : 'text-muted-foreground hover:text-foreground cursor-pointer'
                  }
                >
                  {item}
                </span>
              </span>
            ))}
          </nav>
        ) : (
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold">{sectionTitle}</h1>
            {isDemoMode ? (
              <>
                <Badge
                  variant="outline"
                  className="border-warning/40 bg-warning-bg text-warning"
                >
                  Espacio de demostración
                </Badge>
                <Badge
                  variant="outline"
                  className="hidden border-warning/30 text-warning md:inline-flex"
                >
                  Datos de ejemplo
                </Badge>
              </>
            ) : null}
          </div>
        )}
      </div>

      {/* Right: Notifications, Avatar */}
      <div className="flex items-center gap-4">
        <ThemeToggle />

        {/* Notifications */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="relative"
              aria-label="Notificaciones"
            >
              <Bell className="h-5 w-5" />
              {notificationCount > 0 ? (
                <Badge
                  variant="destructive"
                  className="absolute -right-1 -top-1 h-5 w-5 rounded-full p-0 text-xs animate-pulse-critical"
                >
                  {notificationCount}
                </Badge>
              ) : null}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            sideOffset={10}
            className="w-80 rounded-2xl border-border/80 bg-background/95 p-2 shadow-2xl backdrop-blur-md"
          >
            <DropdownMenuLabel className="rounded-xl border bg-muted/40 px-3 py-3">
              <div className="flex items-center justify-between gap-3">
                <div className="flex flex-col">
                  <span className="font-semibold text-foreground">Notificaciones</span>
                  <span className="text-xs font-normal text-muted-foreground">
                    Aquí aparecerán las alertas y los eventos del espacio de trabajo
                  </span>
                </div>
                {notificationCount > 0 ? (
                  <Badge variant="destructive" className="rounded-full px-2 py-0.5 text-[11px]">
                    {notificationCount} nuevas
                  </Badge>
                ) : null}
              </div>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              disabled
              className="flex flex-col items-start gap-1 rounded-xl border bg-muted/30 px-3 py-3 opacity-100"
            >
              <span className="text-sm font-medium">No hay notificaciones nuevas</span>
              <span className="text-xs text-muted-foreground">
                Las notificaciones aparecerán aquí cuando se generen alertas y eventos.
              </span>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild className="justify-center rounded-xl px-3 py-2.5 text-sm text-primary">
              <Link href="/alerts">Ver todas las notificaciones</Link>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        {/* User Avatar */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="rounded-full"
              aria-label="Menú de usuario"
            >
              <Avatar className="h-8 w-8">
                <AvatarImage src={user?.imageUrl} />
                <AvatarFallback className="bg-primary text-primary-foreground text-sm">
                  {userInitials}
                </AvatarFallback>
              </Avatar>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            sideOffset={10}
            className="w-64 rounded-2xl border-border/80 bg-background/95 p-2 shadow-2xl backdrop-blur-md"
          >
            <DropdownMenuLabel className="flex flex-col rounded-xl border bg-muted/40 px-3 py-3">
              <span className="font-semibold text-foreground">{userName}</span>
              <span className="text-xs font-normal text-muted-foreground">
                {userEmail}
              </span>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="rounded-xl px-3 py-2.5 text-destructive focus:bg-destructive/10 focus:text-destructive"
              onClick={handleSignOut}
            >
              <LogOut className="mr-2 h-4 w-4" />
              Cerrar sesión
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  );
}
