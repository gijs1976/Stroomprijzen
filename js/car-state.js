export function goalCommandState(desired, actual) {
  const manual = desired?.manual;
  if (!manual || Object.keys(manual).length === 0) return "idle";
  const current = actual || {};
  const version = Number(current.statusVersion ?? 0);
  const baseVersion = Number(manual.baseStatusVersion ?? 0);
  if (!Number.isInteger(version) || !Number.isInteger(baseVersion)) return "pending";
  if (version < 0 || baseVersion < 0 || version <= baseVersion) return "pending";
  const measured = Date.parse(current.dataTimestamp);
  const requested = Date.parse(manual.requestedAt);
  const fresh = Number.isFinite(measured) && Number.isFinite(requested) && measured >= requested;
  if (current.lastCommandId === manual.commandId) {
    if (current.commandStatus === "failed") return "failed";
    if (current.commandStatus !== "confirmed" || !fresh) return "pending";
    return current.chargeLimit === manual.goalSoc ? "confirmed" : "failed";
  }
  if (!fresh) return "pending";
  return current.chargeLimit === manual.goalSoc ? "confirmed" : "pending";
}
