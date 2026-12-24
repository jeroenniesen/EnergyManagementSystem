import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { InstallationCheck, type Check } from "./InstallationCheck";
import type { Parallel } from "./CarTrial";

test("proactive installation advice appears before opening the dialog",()=>{
  const text={nl:"Controle",en:"Check"};
  const data: Check={checked_at:"", valid_for:60, vehicle:text, connection:"connected",night:false,
    declared:true,metrics:[],departure:null,target:"balance",heading:text,hint:text,
    items:[{id:"balance",status:"warn",title:text,summary:{nl:"Laadgroep onbekend",en:"Unknown circuit"}, guide:text,facts:[]}]};
  const parallel:Parallel={declared:true,source:"tibber",meter:true,tracking:false,reader:true,
    balancing:true,sessions:[],capture:{code:"prices",summary:{nl:"Tarieven",en:"Prices"},guide:text},
    profile:{days:28,minimum:5,review_minimum:10,samples:0,departures:0,comparable:0,sessions:4,
      session_kwh:42,efficiency_pct:null,active_w:null,low_w:null,high_w:null,learned:false,review:false}};
  const html=renderToStaticMarkup(<InstallationCheck data={data} parallel={parallel} refresh={()=>{}}/>);
  expect(html).toContain("Tarieven");
  expect(html).toContain("Laadgroep onbekend");
  expect(html).toContain("0/10");
  expect(html).not.toContain("4/10");
});
