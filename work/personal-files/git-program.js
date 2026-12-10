import { exec, window } from "herdr";

// Resolve the executable without starting Apple's installer shim. Finder-launched
// apps may not have Homebrew in PATH.
const MAC_GIT_PROBE = `
{ /usr/bin/which -a git; printf '%s\\n' /opt/homebrew/bin/git /usr/local/bin/git; } 2>/dev/null |
while IFS= read -r candidate; do
  case "$candidate" in /*) ;; *) continue ;; esac
  if [ "$candidate" -ef /usr/bin/git ]; then
    developer=$(/usr/bin/xcode-select -p 2>/dev/null) || continue
    candidate="$developer/usr/bin/git"
  fi
  [ -f "$candidate" ] && [ -x "$candidate" ] && ! [ "$candidate" -ef /usr/bin/git ] || continue
  printf '%s\\n' "$candidate"
  break
done`;

async function localMacGit() {
  try {
    const result = await exec("/bin/sh", ["-c", MAC_GIT_PROBE], {timeout:3000});
    const path = result.stdout.replace(/\n$/, "");
    if (result.code === 0 && /^\/[^\r\n\0]+$/.test(path)) return path;
  } catch {}
  return null;
}

let macGit;
export function gitProgram(on) {
  if (on || window()?.platform !== "macos") return "git";
  return macGit ??= localMacGit();
}
