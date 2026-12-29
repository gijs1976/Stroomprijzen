function actualGoalValue(actual) {
  return actual?.rawChargeLimit ?? actual?.chargeLimit;
}

export function goalTarget(desired) {
  if (desired?.target?.goalSoc !== null && desired?.target?.goalSoc !== undefined) {
    return desired.target.goalSoc;
  }
  if (desired?.manual?.goalSoc !== null && desired?.manual?.goalSoc !== undefined) {
    return desired.manual.goalSoc;
  }
  if (desired?.slim?.enabled && desired.slim.goalSoc !== null && desired.slim.goalSoc !== undefined) {
    return desired.slim.goalSoc;
  }
  return null;
}

export function goalCommandState(desired, actual) {
  const manual = desired?.manual;
  if (!manual || Object.keys(manual).length === 0) return "idle";
  const current = actual || {};
  const desiredVersion = Number(desired.desiredVersion ?? 0);
  const completedVersion = Number(current.completedDesiredVersion ?? 0);
  if (desiredVersion > 0 && completedVersion >= desiredVersion) return "idle";
  const version = Number(current.statusVersion ?? 0);
  const baseVersion = Number(manual.baseStatusVersion ?? 0);
  if (!Number.isInteger(version) || !Number.isInteger(baseVersion)) return "pending";
  if (version < 0 || baseVersion < 0 || version <= baseVersion) return "pending";
  const measured = Date.parse(current.dataTimestamp);
  const requested = Date.parse(manual.requestedAt);
  if (current.lastCommandId === manual.commandId) {
    if (current.commandStatus === "failed") return "failed";
    const parsedReadback = Date.parse(current.updatedAt);
    const readback = Number.isFinite(parsedReadback) ? parsedReadback : measured;
    const fresh = Number.isFinite(readback) && Number.isFinite(requested) && readback >= requested;
    if (current.commandStatus !== "confirmed" || !fresh) return "pending";
    return actualGoalValue(current) === manual.goalSoc ? "confirmed" : "failed";
  }
  const fresh = Number.isFinite(measured) && Number.isFinite(requested) && measured >= requested;
  if (!fresh) return "pending";
  return actualGoalValue(current) === manual.goalSoc ? "confirmed" : "pending";
}
