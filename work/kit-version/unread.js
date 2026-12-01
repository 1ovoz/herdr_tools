const MAX_ROWS = 100;
const RETENTION = 30 * 24 * 60 * 60 * 1000;

export function recent(entries, now = Date.now()) {
  if (!Array.isArray(entries)) return [];
  return entries.filter(item => item && Number.isSafeInteger(item.count) && item.count>0 &&
    (item.updated == null || item.updated>=now-RETENTION)).slice(0, MAX_ROWS)
    .map(item => item.updated == null ? {...item,updated:now} : item);
}
// Keep only the label and destination needed to revisit an unread notification.
export function accumulate(entries, notification) {
  const title = String(notification.title || notification.body || "Notification").split("\n")[0].slice(0, 160);
  const terminal = notification.action?.name === "agent.focus" && typeof notification.action.args?.terminal === "string"
    ? notification.action.args.terminal : null;
  const key = JSON.stringify(terminal ? ["agent", terminal] : ["notification", title]);
  entries = recent(entries);
  const prior = entries.find(item => item.key === key);
  const updated = {key, title, terminal, updated: Date.now(), count: Math.min(Number.MAX_SAFE_INTEGER,(prior?.count || 0) + 1)};
  return [updated, ...entries.filter(item => item.key !== key)].slice(0, MAX_ROWS);
}
export function acknowledge(entries, key, all) {
  return entries.flatMap(item => {
    if (item.key !== key) return [item];
    if (all || item.count <= 1) return [];
    return [{...item, count:item.count - 1}];
  });
}
export function unreadCount(entries) {
  return entries.reduce((total, item) => total + item.count, 0);
}
