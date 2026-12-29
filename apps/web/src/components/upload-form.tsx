"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Uploads an archive to the web route handler, which forwards it to the API. */
export function UploadForm({ action }: { action: string }) {
  const router = useRouter();
  const [state, setState] = useState<{ busy: boolean; message?: string; ok?: boolean }>({ busy: false });

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setState({ busy: true });
    try {
      const response = await fetch(action, { method: "POST", body: new FormData(form) });
      const data = (await response.json().catch(() => ({}))) as { message?: string };
      setState({ busy: false, ok: response.ok, message: data.message ?? `Upload failed (HTTP ${response.status}).` });
      if (response.ok) {
        form.reset();
        router.refresh();
      }
    } catch {
      setState({ busy: false, ok: false, message: "The upload did not reach Nimbora. Check your connection." });
    }
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4" encType="multipart/form-data">
      <div className="space-y-1.5">
        <Label htmlFor="upload-file">Archive (.tar.gz or .zip, up to 50 MiB)</Label>
        <Input id="upload-file" name="file" type="file" accept=".tar.gz,.tgz,.zip,application/gzip,application/zip" required />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="upload-root">Root directory (optional)</Label>
        <Input id="upload-root" name="root_directory" placeholder="apps/web" />
      </div>
      <Button type="submit" disabled={state.busy}>
        {state.busy ? "Uploading…" : "Upload"}
      </Button>
      {state.message && (
        <p role={state.ok ? "status" : "alert"} className={state.ok ? "text-sm text-muted-foreground" : "text-sm text-destructive"}>
          {state.message}
        </p>
      )}
    </form>
  );
}
