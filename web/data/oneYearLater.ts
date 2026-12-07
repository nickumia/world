// "One Year Later" trip data for the calendar (public/one-year-later.js, via
// /one-year-later.json) and the route map (/map/road-trip).
//
// Source: content/data/one-year-later.json, built from the CSV next to it by
// scripts/one_year_later.py. A day counts as posted when
// content/posts/spiritualtech/<day>.html exists, so adding a post links it
// everywhere with no other edits.
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import data from '../../content/data/one-year-later.json';

export interface TripDay {
  date: string; // 2024-12-06
  wd: string; // Fri
  day: number | null; // trip day; null on side-quest days
  sq: string | null; // side quest letter
  sqPart: string | null; // "2/6" for multi-day side quests
  state: string;
  places: string; // overlay captions, " | " separated
  videos: [string, string][]; // [youtube id, label]
  lat?: number;
  lng?: number;
  approx?: boolean; // no named place that day; point carried over / state centre
  where?: string; // side-quest days: where the point is ("Long Island, NY")
  spots?: [number, number][]; // side quests in more than one place (D: Long Island + South Florida)
}

export function loadOneYearLater() {
  const dir = join(process.cwd(), 'content/posts/spiritualtech');
  const posted = readdirSync(dir)
    .map((f) => f.match(/^(\d+)\.html$/)?.[1])
    .filter(Boolean)
    .map(Number)
    .sort((a, b) => a - b);
  return {
    days: data.days as TripDay[],
    sideQuests: data.sideQuests as Record<string, { videos: [string, string][] }>,
    posted,
  };
}
