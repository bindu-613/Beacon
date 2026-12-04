export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function timeAgo(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';

  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  const ranges: Array<[number, Intl.RelativeTimeFormatUnit]> = [
    [60, 'second'],
    [3600, 'minute'],
    [86_400, 'hour'],
    [604_800, 'day'],
    [2_592_000, 'week'],
    [31_536_000, 'month'],
  ];

  const formatter = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  let divisor = 1;
  for (const [limit, unit] of ranges) {
    if (Math.abs(seconds) < limit) {
      return formatter.format(-Math.round(seconds / divisor), unit);
    }
    divisor = limit;
  }
  return formatter.format(-Math.round(seconds / 31_536_000), 'year');
}

export function label(value: string): string {
  return value.replace(/_/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase());
}

const RESOLVED_STATUSES = new Set(['resolved', 'closed']);

/** "Open for 3h 0m" until the incident is resolved or closed, then "Resolved after 3h 0m". */
export function durationLabel(
  status: string,
  startedAt: string,
  resolvedAt: string | null,
): string {
  const duration = durationSince(startedAt, resolvedAt);
  return RESOLVED_STATUSES.has(status)
    ? `Resolved after ${duration}`
    : `Open for ${duration}`;
}

export function durationSince(start: string, end: string | null): string {
  const startDate = new Date(start).getTime();
  const endDate = end ? new Date(end).getTime() : Date.now();
  const minutes = Math.max(0, Math.round((endDate - startDate) / 60_000));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}
