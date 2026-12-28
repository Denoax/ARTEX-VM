"use client";

import * as React from "react";

import { ArrowUpRightIcon, CpuIcon, MonitorIcon, PowerIcon, RotateCwIcon, TerminalIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type VMState = Awaited<ReturnType<typeof api.vmWorkspaceStatus>>;

function guestLink(raw?: string): string | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if ((url.protocol !== "http:" && url.protocol !== "https:") || url.username || url.password) return null;
    return url.href;
  } catch {
    return null;
  }
}

export function VmWorkspaceBanner({ controllerOnly = false }: { controllerOnly?: boolean }) {
  const [vm, setVm] = React.useState<VMState | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");

  const refresh = React.useCallback(async () => {
    try {
      setVm(await api.vmWorkspaceStatus());
      setError("");
    } catch {
      setError("VM status is unavailable. Try refreshing in a moment.");
    }
  }, []);

  React.useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const power = async (action: "start" | "shutdown" | "force_off") => {
    if (action === "force_off" && !window.confirm("Force the VM off? Unsaved guest work may be lost.")) return;
    setBusy(true);
    setError("");
    try {
      setVm(await api.vmWorkspacePower(action));
      // Graceful shutdown returns while the guest is still finishing its work.
      window.setTimeout(() => void refresh(), 2000);
    } catch {
      setError(`Could not ${action.replace("_", " ")} the VM.`);
    } finally {
      setBusy(false);
    }
  };

  if (!vm?.enabled && !error) return null;

  const href = guestLink(vm?.guest_url);
  const state = vm?.running ? "Running" : vm?.state || "Checking status";

  return (
    <section
      aria-labelledby="vm-workspace-title"
      className="overflow-hidden rounded-xl bg-card text-card-foreground ring-1 ring-primary/20"
    >
      <div className="flex flex-wrap items-start justify-between gap-4 bg-primary/5 px-5 py-5 sm:px-6">
        <div className="min-w-0 max-w-2xl">
          <p className="flex items-center gap-2 font-semibold text-primary text-xs uppercase tracking-wider">
            <MonitorIcon aria-hidden="true" className="size-4" /> ARTEX Isolated VM
          </p>
          <h2 id="vm-workspace-title" className="mt-2 font-semibold text-xl tracking-tight sm:text-2xl">
            {vm?.name || "Virtual machine workspace"}
          </h2>
          <p className="mt-2 max-w-prose text-muted-foreground text-sm leading-relaxed">
            {controllerOnly
              ? "This dashboard controls power. Open guest ARTEX for coding, files, and commands inside the VM."
              : "Start the VM here, then open guest ARTEX to work inside its own workspace."}
          </p>
        </div>
        <span
          role="status"
          aria-live="polite"
          className="inline-flex shrink-0 items-center gap-2 rounded-full bg-background px-3 py-1.5 font-medium text-xs ring-1 ring-foreground/10"
        >
          <span
            aria-hidden="true"
            className={cn("size-2 rounded-full", vm?.running ? "bg-emerald-500" : "bg-muted-foreground/50")}
          />
          {state}
        </span>
      </div>

      <ol aria-label="How the VM workspace runs" className="grid border-border/70 border-t sm:grid-cols-3">
        <li className="flex gap-3 px-5 py-4 sm:px-6">
          <PowerIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
          <div>
            <p className="font-medium text-sm">Host controller</p>
            <p className="mt-0.5 text-muted-foreground text-xs leading-relaxed">Starts and stops the VM.</p>
          </div>
        </li>
        <li className="flex gap-3 border-border/70 border-t px-5 py-4 sm:border-s sm:border-t-0 sm:px-6">
          <TerminalIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
          <div>
            <p className="font-medium text-sm">Guest ARTEX</p>
            <p className="mt-0.5 text-muted-foreground text-xs leading-relaxed">
              Writes files and runs commands in the VM.
            </p>
          </div>
        </li>
        <li className="flex gap-3 border-border/70 border-t px-5 py-4 sm:border-s sm:border-t-0 sm:px-6">
          <CpuIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
          <div>
            <p className="font-medium text-sm">Host model relay</p>
            <p className="mt-0.5 text-muted-foreground text-xs leading-relaxed">
              Handles local model requests without sharing host files.
            </p>
          </div>
        </li>
      </ol>

      <div className="flex flex-wrap items-center gap-2 border-border/70 border-t px-5 py-4 sm:px-6">
        {vm?.running && (
          <>
            {href && (
              <Button asChild size="sm">
                <a href={href} target="_blank" rel="noopener noreferrer">
                  Open guest ARTEX <ArrowUpRightIcon aria-hidden="true" className="size-3.5" />
                </a>
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={() => void power("shutdown")} disabled={busy}>
              Shut down
            </Button>
            <Button size="sm" variant="destructive" onClick={() => void power("force_off")} disabled={busy}>
              Force off
            </Button>
            {!href && <span className="text-muted-foreground text-xs">Guest panel link is not configured.</span>}
          </>
        )}
        {vm?.enabled && !vm.running && (
          <Button size="sm" onClick={() => void power("start")} disabled={busy}>
            Start VM
          </Button>
        )}
        <Button
          size="icon-sm"
          variant="ghost"
          onClick={() => void refresh()}
          disabled={busy}
          aria-label="Refresh VM status"
        >
          <RotateCwIcon aria-hidden="true" className="size-3.5" />
        </Button>
        {error && (
          <span role="alert" className="text-destructive text-xs">
            {error}
          </span>
        )}
      </div>
    </section>
  );
}
