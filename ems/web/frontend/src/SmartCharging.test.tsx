import {renderToStaticMarkup} from "react-dom/server";
import {expect, test} from "vitest";
import type {Parallel} from "./CarTrial";
import {SmartCharging} from "./SmartCharging";

const profile: NonNullable<Parallel["profile"]> = {
  days:28,minimum:5,review_minimum:10,samples:0,departures:0,comparable:0,sessions:10,
  session_kwh:137.86,efficiency_pct:null,active_w:null,low_w:null,high_w:null,learned:false,review:false,
  evaluation:{confirmed:0,below:0,unknown:0,compared:0,cheaper:0,dearer:0,
              measured_cents:null,planned_cents:null,excluded:{}}
};
const base:Parallel={declared:true,source:"tibber",meter:true,tracking:false,reader:true,
  balancing:true,sessions:[],profile};
const view = (trial: Parallel) => renderToStaticMarkup(
  <SmartCharging trial={trial} profile={profile} readings={()=>{}}/>);

test("missed starts are separate from departures and the older server remains readable",()=>{
  const text = {nl:"Controleer de fasen",en:"Check phases"};
  const html = view({...base,learning:{nightly:true,missed:4,setup:{summary:text,guide:text},
    last:{summary:{nl:"Wachten op tarieven",en:"Waiting for prices"}}}});
  expect(html).toContain("Controleer de fasen");
  expect(html).toContain("Vertrekken met beide plannen");
  expect(html).toContain("0 / 10");
  expect(html).toContain("Wachten op tarieven");
  expect(html).toContain("Elke nacht vol");
  expect(view(base)).not.toContain("Vertrekken met beide plannen");
});

test("shows the single-plan status even while tracking",()=>{
  const text = {nl:"Alleen oorspronkelijk",en:"Original only"};
  expect(view({...base,tracking:true,capture:{code:"single",summary:text,guide:text}}))
    .toContain("Alleen oorspronkelijk");
});
