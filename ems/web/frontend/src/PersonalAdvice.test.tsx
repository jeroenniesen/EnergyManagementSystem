import {expect, test} from "vitest";
import {artValues} from "./PersonalArt";
import {currentDay, preference, type PersonalDayData} from "./PersonalAdvice";

const day: PersonalDayData={
  generated_at:"2026-07-10T15:59:00Z",day:"2026-07-10",zone:"Europe/Amsterdam",
  weekend:false,away:false,usage:null,windows:{},
  tomorrow:{day:"2026-07-11",weekend:true,away:false,windows:{}}
};

test("site time selects the next day at 18:00 and rejects old data",()=>{
  expect(currentDay(day,Date.parse(day.generated_at))).toBe(day);
  expect(currentDay(day,Date.parse("2026-07-10T16:00:00Z"))).toBe(day.tomorrow);
  expect(currentDay(day,Date.parse("2026-07-10T16:20:00Z"))).toBeNull();
  const holiday={...day,away:true};
  expect(currentDay(holiday,Date.parse("2026-07-10T16:00:00Z"))).toBe(holiday);
  expect(currentDay({...day,zone:"missing"},Date.parse(day.generated_at))).toBeNull();
});
test("a one-off correction never becomes a recurring preference",()=>{
  const prefs={weekday:"free",weekend:"late",once:{day:day.day,value:"skip"}} as const;
  expect(preference(prefs,day)).toBe("skip");
  expect(preference(prefs,day.tomorrow)).toBe("late");
  expect(preference(prefs,{...day,day:"2026-07-13"})).toBe("free");
});
test("every home and car size is distinct, invalid stored choices restore original art",()=>{
  for(let i=0;i<6;i++)for(let j=0;j<5;j++)expect(artValues(i+"0"+j+"2")).toEqual([i,0,j,2]);
  for(const key of ["", "standard","6566","0000a","0000\n"])expect(artValues(key)).toBeNull();
});
