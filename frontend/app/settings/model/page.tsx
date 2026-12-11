// ABOUTME(en): Edits the standalone user's local model profiles and selected default.
"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { AppShell } from "@/components/shell/AppShell";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { interpolate } from "@/lib/i18n/dictionary";
import { useT } from "@/lib/i18n/locale-context";
import { ApiError } from "@/lib/api-error";
import { fetchModelSettings, saveModelSettings, type EditableModelProfile, type ModelSettings } from "@/lib/model-settings";

const control = "mt-1 block w-full rounded-[var(--radius-control)] border border-[color:var(--border-strong)] bg-[color:var(--background)] px-3 py-2";
const field = "block text-sm font-medium text-[color:var(--foreground)]";

export default function ModelSettingsPage() {
  const t = useT();
  const labels = t.modelSettings;
  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [profiles, setProfiles] = useState<EditableModelProfile[]>([]);
  const [defaultId, setDefaultId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"loadError" | "saveError" | "conflict" | null>(null);

  const setFromServer = useCallback((value: ModelSettings) => {
    setSettings(value);
    setProfiles(value.profiles.map(({ id, provider, model, endpoint }) => ({ id, provider, model, endpoint })));
    setDefaultId(value.default_profile_id);
  }, []);

  useEffect(() => {
    let active = true;
    void fetchModelSettings().then(
      (result) => { if (active) setFromServer(result); },
      () => { if (active) setError("loadError"); },
    );
    return () => { active = false; };
  }, [setFromServer]);

  function changeProfile(id: string, changes: Partial<EditableModelProfile>) {
    setProfiles(current => current.map(profile => profile.id === id ? { ...profile, ...changes } : profile));
  }

  function addProfile() {
    if (!settings) return;
    const id = crypto.randomUUID();
    setProfiles(current => [...current, { id, provider: "openai", model: "", endpoint: settings.presets.openai }]);
    setDefaultId(current => current ?? id);
  }

  function removeProfile(id: string) {
    const remaining = profiles.filter(profile => profile.id !== id);
    setProfiles(remaining);
    if (defaultId === id) setDefaultId(remaining[0]?.id ?? null);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings || busy) return;
    setBusy(true);
    setError(null);
    try {
      const update = profiles.map(({ api_key, ...profile }) =>
        api_key?.trim() ? { ...profile, api_key: api_key.trim() } : profile,
      );
      setFromServer(await saveModelSettings(settings.revision, update, defaultId));
    } catch (cause) {
      setError(cause instanceof ApiError && cause.code === "model_settings_conflict" ? "conflict" : "saveError");
    } finally {
      setBusy(false);
    }
  }

  const providerNames: Readonly<Record<string, string>> = labels.providers;
  return (
    <AppShell screenId="model-settings" screenLabel={labels.title} reportContext={false} contentMaxWidth={840}>
      <main className="py-6">
        <Link href="/reports" className="text-sm text-[color:var(--muted-foreground)] no-underline">{t.shell.allReports}</Link>
        <h1 className="mt-4 text-[length:var(--text-title-size)] font-semibold">{labels.title}</h1>
        <p className="mt-2 text-sm text-[color:var(--foreground-secondary)]">{labels.intro}</p>
        {error ? <div className="mt-4"><InlineAlert variant="error">{labels[error]}</InlineAlert></div> : null}
        {!settings && !error ? <p role="status" className="mt-5">{labels.loading}</p> : null}
        {settings ? (
          <form onSubmit={save} className="mt-6 space-y-6">
            {settings.pending_restart ? <InlineAlert variant="success">{labels.pendingRestart}</InlineAlert> : null}
            {profiles.length ? (
              <label className={field}>
                {labels.defaultModel}
                <select className={control} value={defaultId ?? ""} onChange={event => setDefaultId(event.target.value)} disabled={busy}>
                  {profiles.map(profile => (
                    <option key={profile.id} value={profile.id}>
                      {profile.model || providerNames[profile.provider] || profile.provider}
                    </option>
                  ))}
                </select>
              </label>
            ) : <p className="text-sm text-[color:var(--muted-foreground)]">{labels.empty}</p>}
            {profiles.map((profile, index) => {
              const saved = settings.profiles.find(item => item.id === profile.id);
              const hasSavedKey = saved?.has_api_key && saved.provider === profile.provider
                && saved.endpoint === profile.endpoint.trim().replace(/\/+$/, "");
              const label = profile.model || providerNames[profile.provider] || profile.provider;
              return (
                <fieldset key={profile.id} disabled={busy} className="border-t border-[color:var(--border)] pt-4">
                  <legend className="sr-only">{interpolate(labels.profileLabel, { index: index + 1 })}</legend>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <label className={field}>
                      {labels.provider}
                      <select className={control} value={profile.provider} onChange={event => {
                        const provider = event.target.value;
                        changeProfile(profile.id, { provider, endpoint: settings.presets[provider], api_key: "" });
                      }}>
                        {Object.keys(settings.presets).map(provider => (
                          <option key={provider} value={provider}>{providerNames[provider] || provider}</option>
                        ))}
                      </select>
                    </label>
                    <label className={field}>
                      {labels.modelId}
                      <input className={control} value={profile.model} required maxLength={200}
                        onChange={event => changeProfile(profile.id, { model: event.target.value })} />
                    </label>
                    <label className={`${field} sm:col-span-2`}>
                      {labels.endpoint}
                      <input className={control} type="url" value={profile.endpoint} required maxLength={1000}
                        onChange={event => changeProfile(profile.id, { endpoint: event.target.value })} />
                    </label>
                    <label className={`${field} sm:col-span-2`}>
                      {labels.apiKey}
                      <input className={control} type="password" autoComplete="off" value={profile.api_key ?? ""}
                        required={!hasSavedKey} maxLength={4096}
                        placeholder={hasSavedKey ? labels.keySaved : undefined}
                        onChange={event => changeProfile(profile.id, { api_key: event.target.value })} />
                    </label>
                  </div>
                  <div className="mt-3 flex justify-end">
                    <Button variant="secondary" size="sm" onClick={() => removeProfile(profile.id)}
                      aria-label={interpolate(labels.removeProfile, { model: label })}>{labels.remove}</Button>
                  </div>
                </fieldset>
              );
            })}
            <div className="flex flex-wrap gap-3">
              <Button variant="secondary" disabled={busy} disabledReason={labels.saving}
                onClick={addProfile}>{labels.add}</Button>
              <Button variant="primary" type="submit" disabled={busy} disabledReason={labels.saving}>
                {busy ? labels.saving : labels.save}
              </Button>
            </div>
          </form>
        ) : null}
      </main>
    </AppShell>
  );
}
