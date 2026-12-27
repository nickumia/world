// The Commons' 2027 plan and what's done so far, shown on /commons and
// /commons/research. The words and dates come from the grant kit (nickumia's
// doc, pieces 4 and 5): change them there first, then here. Budget amounts,
// the funder log and anything unreleased stay in the kit, never here.
import { letterList } from './letters';
import { commons } from './site';

// The kit's one-line summary in two parts: its first sentence, set large at
// the top of /commons, and the rest.
const cut = commons.blurb.indexOf('. ') + 1;
export const hook = commons.blurb.slice(0, cut);
export const summary = commons.blurb.slice(cut + 1);

export const playlist = 'https://www.youtube.com/playlist?list=PLOxF6dnRsrVdTPYzkdycpI54zevecF5EW';
export const tracker = 'https://github.com/nickumia/world/issues/240';

// Each monthly conversation as it's released (newest last). The counts on
// /commons follow this list.
export const episodes: { title: string; date: string; link: string }[] = [];
export const episodesPlanned = 9;

// What the road trip already produced, from the kit's core case (piece 1).
export const fieldwork = { days: 330, states: 50, vlogs: '38', shorts: 'about 615' };

// Out before the 2027 plan: two on the playlist, one from before the trip.
const firstConversations = 3;

// From nickumia's log of the second round of street conversations (October
// to December 2027). 
const streetConversations = 0;
const peopleHelped = 0;

export const milestones: { when: string; what: string; done?: number; of?: number }[] = [
  { when: 'January to September', what: 'Nine conversations from the road, one a month', done: episodes.length, of: episodesPlanned },
  { when: 'October to December', what: 'A second round of street conversations, with free, hands-on tech help' },
  { when: 'By the end of the year', what: 'A research brief on what the conversations show' },
];

// The numbers across the top of /commons. A count shows once it's above 0.
export const counts = [
  { n: fieldwork.days, what: 'days on the road' },
  { n: fieldwork.states, what: 'states' },
  { n: firstConversations + episodes.length, what: 'conversations out' },
  { n: letterList.length, what: letterList.length === 1 ? 'letter published' : 'letters published' },
  { n: streetConversations, what: 'new street conversations' },
  { n: peopleHelped, what: 'people helped with their tech' },
].filter((c) => c.n > 0);
