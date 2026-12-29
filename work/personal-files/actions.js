import { appHome, exec, readTextFile, writeTextFile, setShared } from "herdr";

export const jobId = () => Array.from({length:32}, () => Math.floor(Math.random()*16).toString(16)).join("");

export async function bridge(request) {
  if (request.action !== "save-text") return callHelper(request);

  // Herdr exec accepts argv, not stdin. Never stringify an editor body into argv.
  const {job, source, on, text, editToken} = request;
  const failed = {ok:false, code:"edit_failed", error:"Could not save the file."};
  if (typeof text !== "string" || !editToken) return failed;
  if (text.length > 256 * 1024) return {ok:false, code:"edit_limit", error:"File too large."};
  let ticket, result;
  try {
    const ready = await callHelper({action:"edit-prepare", job});
    if (!ready.ok) return failed;
    ticket = ready.ticket;
    await writeTextFile(ready.path, JSON.stringify({text, editToken}), null);
    result = await callHelper({action:"save-text", job, source, on, ticket});
  } catch {
    return failed;
  } finally {
    if (ticket && !result?.ok) await callHelper({action:"edit-discard", job, ticket}).catch(()=>{});
  }
  if (result.ok) {
    // The save is already committed even if the Files panel has gone away.
    try { setShared("personal-files.changed", {id:job, on:on ?? null}); } catch {}
  }
  return result;
}

async function callHelper(request) {
  const home = appHome();
  const config = JSON.parse(await readTextFile(`${home}/mods/personal-files/runtime.json`));
  const result = await exec(config.python, ["-X", "utf8", `${home}/mods/personal-files/bridge.py`, "--hc", config.hc, "--home", home, "--request", JSON.stringify(request)], { timeout: 600000 });
  if (result.code !== 0) throw new Error("File helper stopped. Check the host connection and retry.");
  try { return JSON.parse(result.stdout); }
  catch { throw new Error("The file helper did not return a valid result."); }
}

export function uploadRequests(paths, directory, on) {
  return paths.map(source => ({action:"upload",source,directory,on,job:jobId()}));
}
