// Display helpers. Money is integer cents; dates arrive as ISO strings.

export function formatMoney(cents: number, currency: string): string {
  return new Intl.NumberFormat('en-GB', {
    style: 'currency',
    currency,
    minimumFractionDigits: cents % 100 === 0 ? 0 : 2,
  }).format(cents / 100);
}

/** "07:10" from "2026-12-08T07:10:00". Read from the string: the time is the airport's wall clock, not the viewer's. */
export const clockTime = (iso: string) => iso.slice(11, 16);

const dayFormat = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' });

/** "Tue 8 Dec" from an ISO date or datetime. */
export const shortDate = (iso: string) => dayFormat.format(utcDay(iso));

/** Whole days between two ISO dates: hotel nights, or +1 for a flight landing the next day. */
export const daysBetween = (from: string, to: string) => Math.round((utcDay(to) - utcDay(from)) / 86_400_000);

function utcDay(iso: string): number {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  return Date.UTC(y, m - 1, d);
}

/** "4h 25m" from 265, "5h" from 300. */
export const formatDuration = (minutes: number) => {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h === 0 ? `${m}m` : m === 0 ? `${h}h` : `${h}h ${m}m`;
};

/** "LY" from "LY 2371" or "LY2371": the airline code at the start of every flight number. */
export const carrierCode = (flightNumber: string) => flightNumber.replace(/\s/g, '').slice(0, 2).toUpperCase();
