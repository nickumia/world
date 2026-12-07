import { loadOneYearLater } from '../data/oneYearLater';

export const GET = () =>
  new Response(JSON.stringify(loadOneYearLater()), { headers: { 'Content-Type': 'application/json' } });
