export const MEETING_THEME_NAMES = {
  "minimal-academic": "极简学术风",
  "dark-tech": "深色科技风",
  nature: "Nature 风格",
  ieee: "IEEE 学术风",
  "modern-business": "现代商务风",
} as const;

export type MeetingThemeId = keyof typeof MEETING_THEME_NAMES;
export const DEFAULT_MEETING_THEME: MeetingThemeId = "minimal-academic";

type Rectangle = { x: number; y: number; w: number; h: number; color: string };
type MeetingTheme = {
  background: string;
  heading: string;
  body: string;
  secondary: string;
  headingFont: string;
  bodyFont: string;
  headingSize: number;
  decoration: Rectangle[];
  gantt: {
    day: string;
    alternateDay: string;
    border: string;
    bars?: { todo: string; doing: string; blocked: string; done: string; cancelled: string };
  };
};

const SANS = "Microsoft YaHei";

export const MEETING_THEMES: Record<MeetingThemeId, MeetingTheme> = {
  "minimal-academic": {
    background: "F4F7FC", heading: "123055", body: "182842", secondary: "405575",
    headingFont: SANS, bodyFont: SANS, headingSize: 30, decoration: [],
    gantt: { day: "F8FAFD", alternateDay: "EDF2F8", border: "DDE6F0" },
  },
  "dark-tech": {
    background: "0D1724", heading: "E7F7FC", body: "E4EDF6", secondary: "ABBFD6",
    headingFont: SANS, bodyFont: SANS, headingSize: 31,
    decoration: [
      { x: 0.56, y: 0.55, w: 0.07, h: 0.65, color: "56DCEA" },
      { x: 0.85, y: 6.9, w: 11.6, h: 0.02, color: "344F68" },
    ],
    gantt: {
      day: "18283A", alternateDay: "21364C", border: "3A5068",
      bars: { todo: "A3B7CE", doing: "56DCEA", blocked: "FFA76D", done: "6DDDB4", cancelled: "899CB3" },
    },
  },
  nature: {
    background: "FAF6ED", heading: "642D3E", body: "332D2B", secondary: "66544E",
    headingFont: "SimSun", bodyFont: SANS, headingSize: 31,
    decoration: [
      { x: 0.85, y: 1.23, w: 1.2, h: 0.035, color: "954458" },
      { x: 12.68, y: 0.55, w: 0.03, h: 6.38, color: "DAC8BA" },
    ],
    gantt: { day: "FEFBF5", alternateDay: "F4EEE2", border: "E6D8C8" },
  },
  ieee: {
    background: "FFFFFF", heading: "FFFFFF", body: "162844", secondary: "435973",
    headingFont: SANS, bodyFont: SANS, headingSize: 28,
    decoration: [
      { x: 0, y: 0, w: 13.33, h: 1.27, color: "083671" },
      { x: 0.85, y: 6.85, w: 11.6, h: 0.02, color: "4580B7" },
    ],
    gantt: { day: "F6FAFF", alternateDay: "EAF4FD", border: "D1E3F6" },
  },
  "modern-business": {
    background: "EAF4EF", heading: "153E34", body: "1B342D", secondary: "36584C",
    headingFont: SANS, bodyFont: SANS, headingSize: 32,
    decoration: [
      { x: 0.65, y: 1.28, w: 12.0, h: 5.54, color: "FFFFFF" },
      { x: 0.85, y: 0.32, w: 0.62, h: 0.07, color: "207D5F" },
    ],
    gantt: { day: "F4FAF7", alternateDay: "EAF5EE", border: "D0E7DA" },
  },
};
