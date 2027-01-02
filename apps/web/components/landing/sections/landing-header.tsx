"use client";

/**
 * Test Suite ID: TASK-FRT-200
 * Backlog Task: TASK-FRT-200
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import type { LandingCopy, LandingLocale } from "../copy";
import { LandingAuthButtons } from "../landing-auth-buttons";
import { cn } from "@/lib/utils";

type LandingHeaderProps = Readonly<{
  copy: LandingCopy["header"];
  locale: LandingLocale;
}>;

export function LandingHeader({ copy, locale }: LandingHeaderProps) {
  const [open, setOpen] = useState(false);
  const a11y =
    locale === "es"
      ? { nav: "Principal", mobileNav: "Principal móvil", menu: "Menú", close: "Cerrar menú" }
      : { nav: "Main", mobileNav: "Main mobile", menu: "Menu", close: "Close menu" };

  useEffect(() => {
    if (!open) return;

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const labels = {
    signIn: copy.signIn,
    joinPilot: copy.cta,
    workspace: copy.workspace,
  };

  return (
    <>
      <header className="sticky top-0 z-50 border-b border-brand-line-soft bg-brand-alabaster/95 backdrop-blur">
        <div className="mx-auto flex h-20 max-w-[1200px] items-center justify-between px-6">
          <Link
            className="font-brand-display text-2xl font-medium tracking-normal text-brand-ink"
            href={locale === "es" ? "/" : "/en"}
          >
            C2Pro
          </Link>
          <a
            className="hidden font-mono text-[0.7rem] uppercase tracking-[0.16em] text-brand-muted hover:text-brand-accent-ink md:inline"
            href="https://www.ai-gen.ai"
            rel="noopener"
          >
            · {copy.microTag}
          </a>
          <nav aria-label={a11y.nav} className="hidden items-center gap-7 md:flex">
            {copy.nav.map((item) => (
              <a
                className="text-sm text-brand-slate hover:text-brand-accent-ink"
                href={item.href}
                key={item.href}
              >
                {item.label}
              </a>
            ))}
            <Link
              className="font-mono text-xs uppercase tracking-[0.16em] text-brand-muted hover:text-brand-accent-ink"
              href={copy.localeSwitch.href}
            >
              {copy.localeSwitch.label}
            </Link>
          </nav>
          <div className="hidden md:block">
            <LandingAuthButtons labels={labels} />
          </div>
          <button
            aria-expanded={open}
            aria-label={a11y.menu}
            className="inline-flex h-10 w-10 items-center justify-center rounded-[14px] border border-brand-line text-brand-ink md:hidden"
            onClick={() => setOpen((value) => !value)}
            type="button"
          >
            <span className="sr-only">{a11y.menu}</span>
            <span className="relative block h-4 w-5">
              <span
                className={cn(
                  "absolute left-0 top-1 block h-0.5 w-5 bg-current transition-transform",
                  open && "translate-y-[3px] rotate-45",
                )}
              />
              <span
                className={cn(
                  "absolute bottom-1 left-0 block h-0.5 w-5 bg-current transition-transform",
                  open && "-translate-y-[3px] -rotate-45",
                )}
              />
            </span>
          </button>
        </div>
      </header>
      {/*
        El panel vive fuera del header a propósito: `backdrop-blur` en el header lo convierte en el
        bloque contenedor de sus descendientes `fixed`, y el panel se quedaba con la altura del
        header (49 px medidos a 390x844) en vez de ocupar la pantalla. Como hermano del header,
        `top-20 bottom-0` se mide contra la ventana.
      */}
      {open ? (
        <div
          aria-label={a11y.menu}
          className="fixed inset-x-0 bottom-0 top-20 z-40 overflow-y-auto border-t border-brand-line bg-brand-alabaster px-6 py-6 shadow-lg md:hidden"
          role="dialog"
        >
          <nav aria-label={a11y.mobileNav} className="grid gap-4">
            {copy.nav.map((item) => (
              <a
                className="text-lg text-brand-ink"
                href={item.href}
                key={item.href}
                onClick={() => setOpen(false)}
              >
                {item.label}
              </a>
            ))}
            <Link href={copy.localeSwitch.href}>{copy.localeSwitch.label}</Link>
          </nav>
          <div className="mt-6">
            <LandingAuthButtons labels={labels} />
          </div>
        </div>
      ) : null}
    </>
  );
}
