// RPA-1330: commit a validated proposals upload into Postgres.
// Auth: x-loader-key header must match the LOADER_KEY secret. The app's anon key cannot write.
// Body: { rows, source_system?, source_file_id? }                      -> admin_load_proposals (web app upload)
//       { rows, contracts?, cleaning_log?, source_system?, source_file_id? } -> admin_load_bundle (Colab cleanup push)
import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "npm:@supabase/supabase-js@2.45.4";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-loader-key",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });

function safeEqual(a: string, b: string) {
  if (a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  if (req.method !== "POST") return json({ error: "POST only" }, 405);

  const expected = Deno.env.get("LOADER_KEY");
  if (!expected) return json({ error: "LOADER_KEY secret is not set on this project" }, 503);
  const given = req.headers.get("x-loader-key") ?? "";
  if (!safeEqual(given, expected)) return json({ error: "invalid loader key" }, 401);

  let body: { rows?: unknown; contracts?: unknown; cleaning_log?: unknown; source_system?: string; source_file_id?: string };
  try { body = await req.json(); } catch { return json({ error: "body must be JSON" }, 400); }
  if (!Array.isArray(body.rows) || body.rows.length === 0) return json({ error: "rows must be a non-empty array" }, 400);
  if (body.rows.length > 5000) return json({ error: "limit 5000 rows" }, 413);
  for (const k of ["contracts", "cleaning_log"] as const) {
    if (body[k] !== undefined && !Array.isArray(body[k])) return json({ error: `${k} must be an array` }, 400);
    if (Array.isArray(body[k]) && (body[k] as unknown[]).length > 20000) return json({ error: `${k}: limit 20000` }, 413);
  }

  const sb = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, {
    auth: { persistSession: false },
  });
  const bundle = Array.isArray(body.contracts) || Array.isArray(body.cleaning_log);
  const sourceSystem = (body.source_system ?? (bundle ? "colab" : "web_upload")).slice(0, 40);
  const sourceFile = (body.source_file_id ?? "upload").slice(0, 200);
  const { data, error } = bundle
    ? await sb.rpc("admin_load_bundle", {
        p_rows: body.rows, p_contracts: body.contracts ?? [], p_cleaning_log: body.cleaning_log ?? [],
        p_source_system: sourceSystem, p_source_file_id: sourceFile,
      })
    : await sb.rpc("admin_load_proposals", { p_rows: body.rows, p_source_system: sourceSystem, p_source_file_id: sourceFile });
  if (error) return json({ error: error.message }, 500);
  return json(data);
});
