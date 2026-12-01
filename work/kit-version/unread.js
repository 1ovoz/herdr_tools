// Keep only the label and destination needed to revisit an unread notification.
export function accumulate(entries, notification) {
  const title = String(notification.title || notification.body || "Notification").split("\n")[0].slice(0, 160);
  const terminal = notification.action?.name === "agent.focus" && typeof notification.action.args?.terminal === "string"
    ? notification.action.args.terminal : null;
  const key = JSON.stringify(terminal ? ["agent", terminal] : ["notification", title]);
  const prior = entries.find(item => item.key === key);
  const updated = {key, title, terminal, count: (prior?.count || 0) + 1};
  return [updated, ...entries.filter(item => item.key !== key)];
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
