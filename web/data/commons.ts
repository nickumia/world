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

// The question the Commons studies, shown on /commons and /commons/research.
export const question =
  'How do people grow the ability to notice the moments they would otherwise miss, and when does technology ' +
  'help or get in the way?';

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

// What the Commons does, and what that changes for people (piece 3).
export const does: { verb: string; what: string; change: string; link?: { text: string; href: string } }[] = [
  {
    verb: 'Listen',
    what: 'Street conversations about technology and meaning, with free, hands-on help and nothing to sell.',
    change: 'People leave with technology that works better for them, and a few minutes of being listened to.',
  },
  {
    verb: 'Share',
    what: 'Recorded conversations, letters and a research brief, free to watch and read.',
    change: 'People hear how others see technology in their lives, and get a few plain ways to notice where their attention goes.',
  },
  {
    verb: 'Build',
    what: 'Simple tools with open code, and a guide to each. Run your own copy for free, or use the hosted one.',
    link: { text: 'See the tools →', href: '/tools' },
    change: 'Anyone can run or copy the tools, and other designers can learn why they exist.',
  },
];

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
