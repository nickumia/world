// The Commons' 2027 plan and what's done so far, shown on /commons and
// /commons/research. The words and dates come from the grant kit (nickumia's
// doc, pieces 4 and 5): change them there first, then here. Budget amounts,
// the funder log and anything unreleased stay in the kit, never here.
import { letterList } from './letters';

export const tracker = 'https://github.com/nickumia/world/issues/240';

// Each monthly conversation as it's released (newest last). The count on
// /commons follows this list.
export const episodes: { title: string; date: string; link: string }[] = [];
export const episodesPlanned = 9;

// What the road trip already produced, from the kit's core case (piece 1).
export const fieldwork = { days: 330, states: 50, vlogs: '38', shorts: 'about 615' };

// Out before the 2027 plan: two on the playlist, one from before the trip.
const firstConversations = 3;

// From nickumia's log of the second round of street conversations (October
// to December 2027). They show on /commons once they're above 0.
const streetConversations = 0;
const peopleHelped = 0;

export const milestones: { when: string; what: string }[] = [
  { when: 'January to September', what: 'Nine conversations from the road, one a month' },
  { when: 'October to December', what: 'A second round of street conversations, with free, hands-on tech help' },
  { when: 'By the end of the year', what: 'A research brief on what the conversations show' },
  { when: 'Along the way', what: 'A new letter at each major discovery or milestone' },
];

export const progress = [
  { n: firstConversations, count: `${firstConversations}`, what: 'conversations already out' },
  { n: 1, count: `${episodes.length} of ${episodesPlanned}`, what: 'monthly conversations released' },
  { n: letterList.length, count: `${letterList.length}`, what: letterList.length === 1 ? 'letter published' : 'letters published' },
  { n: streetConversations, count: `${streetConversations}`, what: 'new street conversations held' },
  { n: peopleHelped, count: `${peopleHelped}`, what: 'people helped with their tech' },
].filter((p) => p.n > 0);
