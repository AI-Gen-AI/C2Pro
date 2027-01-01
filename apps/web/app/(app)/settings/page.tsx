'use client';

import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { friendlyError } from '@/lib/ui/user-messages';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Separator } from '@/components/ui/separator';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useClerk } from '@clerk/nextjs';
import { User, Bell, Shield } from 'lucide-react';
import {
  useGetMeApiV1AuthMeGet,
  useUpdateMeApiV1AuthMePut,
} from '@/lib/api/generated/authentication/authentication';

/**
 * Test Suite ID: TASK-1347
 * Route Coverage: Settings page uses generated auth profile endpoints.
 */
export default function SettingsPage() {
  const { data, isLoading, error } = useGetMeApiV1AuthMeGet();
  const updateMe = useUpdateMeApiV1AuthMePut();
  const clerk = useClerk();
  const profile = ((data as { user?: {
    email?: string | null;
    first_name?: string | null;
    last_name?: string | null;
    phone?: string | null;
    role?: string | null;
  }; tenant?: { name?: string | null } } | undefined)?.user
    ? (data as {
        user?: {
          email?: string | null;
          first_name?: string | null;
          last_name?: string | null;
          phone?: string | null;
          role?: string | null;
        };
        tenant?: { name?: string | null };
      })
    : (data as { data?: {
        user?: {
          email?: string | null;
          first_name?: string | null;
          last_name?: string | null;
          phone?: string | null;
          role?: string | null;
        };
        tenant?: { name?: string | null };
      } } | undefined)?.data) ?? { user: undefined, tenant: undefined };

  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [emailNotifications, setEmailNotifications] = useState(true);
  const [criticalAlerts, setCriticalAlerts] = useState(true);
  const [weeklyReports, setWeeklyReports] = useState(false);
  const [phone, setPhone] = useState('');
  const [profileSaved, setProfileSaved] = useState(false);
  const [profileErrors, setProfileErrors] = useState<{
    firstName?: string;
    phone?: string;
  }>({});

  useEffect(() => {
    if (!profile.user) {
      return;
    }

    setFirstName(profile.user.first_name ?? '');
    setLastName(profile.user.last_name ?? '');
    setPhone(profile.user.phone ?? '');
  }, [profile.user?.first_name, profile.user?.last_name, profile.user?.phone]);

  const validateProfile = () => {
    const nextErrors: {
      firstName?: string;
      phone?: string;
    } = {};

    if (!firstName.trim()) {
      nextErrors.firstName = 'El nombre es obligatorio';
    }

    if (phone.trim() && !/^[+\d\s()-]{7,}$/.test(phone.trim())) {
      nextErrors.phone = 'Introduce un teléfono válido';
    }

    setProfileErrors(nextErrors);
    return Object.keys(nextErrors).length === 0;
  };

  const handleSaveProfile = async () => {
    setProfileSaved(false);
    if (!validateProfile()) {
      return;
    }

    await updateMe.mutateAsync({
      data: {
        first_name: firstName.trim() || null,
        last_name: lastName.trim() || null,
        phone: phone.trim() || null,
        preferences: {
          email_notifications: emailNotifications,
          critical_alerts: criticalAlerts,
          weekly_reports: weeklyReports,
        },
      },
    });
    setProfileSaved(true);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-foreground">Ajustes</h1>
        <p className="text-sm text-muted-foreground">
          Gestiona los datos de tu cuenta y tus preferencias
        </p>
      </div>

      <Tabs defaultValue="profile" className="space-y-6">
        <TabsList>
          <TabsTrigger value="profile">
            <User className="mr-2 h-4 w-4" />
            Perfil
          </TabsTrigger>
          <TabsTrigger value="notifications">
            <Bell className="mr-2 h-4 w-4" />
            Notificaciones
          </TabsTrigger>
          <TabsTrigger value="security">
            <Shield className="mr-2 h-4 w-4" />
            Seguridad
          </TabsTrigger>
        </TabsList>

        <TabsContent value="profile" className="space-y-6">
          <div className="rounded-lg border bg-card p-6">
            <h2 className="mb-4 text-lg font-semibold">Datos del perfil</h2>
            {isLoading ? (
              <p className="text-sm text-muted-foreground">Cargando el perfil...</p>
            ) : error ? (
              <p className="text-sm text-destructive">
                {friendlyError(error, 'No se pudo cargar el perfil')}
              </p>
            ) : (
              <div className="space-y-4">
                <div className="grid gap-2">
                  <Label htmlFor="first-name">Nombre</Label>
                  <Input
                    id="first-name"
                    value={firstName}
                    onChange={(event) => {
                      setFirstName(event.target.value);
                      setProfileErrors((current) => ({ ...current, firstName: undefined }));
                    }}
                    placeholder="Ana"
                  />
                  {profileErrors.firstName ? (
                    <p className="text-sm text-destructive">{profileErrors.firstName}</p>
                  ) : null}
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="last-name">Apellidos</Label>
                  <Input
                    id="last-name"
                    value={lastName}
                    onChange={(event) => setLastName(event.target.value)}
                    placeholder="Torres"
                  />
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="email">Correo electrónico</Label>
                  <Input
                    id="email"
                    value={profile.user?.email ?? ''}
                    readOnly
                    type="email"
                  />
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="phone">Teléfono</Label>
                  <Input
                    id="phone"
                    value={phone}
                    onChange={(event) => {
                      setPhone(event.target.value);
                      setProfileErrors((current) => ({ ...current, phone: undefined }));
                    }}
                    placeholder="+34 600 000 000"
                  />
                  {profileErrors.phone ? (
                    <p className="text-sm text-destructive">{profileErrors.phone}</p>
                  ) : null}
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="role">Rol</Label>
                  <Input id="role" value={profile.user?.role ?? ''} readOnly />
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="company">Empresa</Label>
                  <Input
                    id="company"
                    value={profile.tenant?.name ?? ''}
                    readOnly
                    placeholder="Constructora Norte"
                  />
                </div>
                <Button onClick={handleSaveProfile} disabled={updateMe.isPending}>
                  Guardar cambios del perfil
                </Button>
                {profileSaved ? (
                  <p className="text-sm text-muted-foreground">Perfil guardado.</p>
                ) : null}
              </div>
            )}
          </div>
        </TabsContent>

        <TabsContent value="notifications" className="space-y-6">
          <div className="rounded-lg border bg-card p-6">
            <h2 className="mb-4 text-lg font-semibold">
              Preferencias de notificaciones
            </h2>
            <div className="space-y-6">
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <Label>Notificaciones por correo</Label>
                  <p className="text-sm text-muted-foreground">
                    Recibe correos cuando ocurra algo importante
                  </p>
                </div>
                <Switch
                  checked={emailNotifications}
                  onCheckedChange={setEmailNotifications}
                />
              </div>
              <Separator />
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <Label>Alertas críticas</Label>
                  <p className="text-sm text-muted-foreground">
                    Avísame al instante de las alertas críticas
                  </p>
                </div>
                <Switch
                  checked={criticalAlerts}
                  onCheckedChange={setCriticalAlerts}
                />
              </div>
              <Separator />
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <Label>Informes semanales</Label>
                  <p className="text-sm text-muted-foreground">
                    Recibe cada semana un resumen de tus proyectos
                  </p>
                </div>
                <Switch
                  checked={weeklyReports}
                  onCheckedChange={setWeeklyReports}
                />
              </div>
            </div>
          </div>
        </TabsContent>

        <TabsContent value="security" className="space-y-6">
          <div className="rounded-lg border bg-card p-6">
            <h2 className="mb-2 text-lg font-semibold">Seguridad de la cuenta</h2>
            <p className="mb-4 text-sm text-muted-foreground">
              La contraseña y la verificación en dos pasos (2FA) se gestionan desde
              tu cuenta de acceso, no desde esta pantalla.
            </p>
            <Button variant="outline" onClick={() => clerk.openUserProfile()}>
              Gestionar mi cuenta
            </Button>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
