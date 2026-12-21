import {renderToStaticMarkup} from "react-dom/server";
import {expect, test} from "vitest";
import {setLangForTests} from "./i18n";
import {ChargingCosts,type Report} from "./ChargingCosts";

const sample: Report={status:"online",access:"ReadWrite",year:2026,months:[
  {month:"2026-12",wh:100000,net:1020,fee:1200,cost:2220,sessions:[
    {end:"2026-12-19T13:00:00Z",state:"matched",charger_wh:100000,homewizard_wh:99999,
      joulo_wh:100000,fee:1200,cost:2220}
  ]}]};
test("month uses the estimated fee once and never deducts the annual payout",()=>{
  setLangForTests("nl");
  const html=renderToStaticMarkup(<ChargingCosts report={{...sample,position:{paid:9912,reserved:0,payable:0}}}/>);
  expect(html).toContain("10,20");
  expect(html).toContain("0,10");
  expect(html).not.toContain("99,12");
});
test("missing amounts and blocked readings are explicit",()=>{
  setLangForTests("nl");
  const html=renderToStaticMarkup(<ChargingCosts report={{...sample,access:"blocked",status:"offline",
    months:[{...sample.months[0],net:null,fee:null}]}}/>);
  expect(html).toContain("Vóór vergoeding");
  expect(html).toContain("geblokkeerd");
  expect(html).toContain("tijdelijk niet bereikbaar");
  expect(html).not.toContain("0,00");
});
