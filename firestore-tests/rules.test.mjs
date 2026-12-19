import { initializeTestEnvironment, assertFails, assertSucceeds } from "@firebase/rules-unit-testing";
import { readFileSync } from "fs";
import { doc, getDoc, setDoc, updateDoc, collection, getDocs } from "firebase/firestore";

const env = await initializeTestEnvironment({ projectId: "demo-claimpilot",
  firestore: { rules: readFileSync("../firestore.rules", "utf8"), host: "127.0.0.1", port: 8085 } });
await env.withSecurityRulesDisabled(async (c) => {
  const db = c.firestore();
  await setDoc(doc(db, "claims/c1"), { status: "APPROVED" });
  await setDoc(doc(db, "payments/c1"), { status: "SIMULATED" });
  await setDoc(doc(db, "users/old"), { full_name: "Old", role: "admin" });
  await setDoc(doc(db, "farmer_profiles/f1"), { firebase_uid: "f1" });
  await setDoc(doc(db, "farmer_profiles/f2"), { firebase_uid: "f2" });
  await setDoc(doc(db, "farms/farmA"), { farmer_uid: "f1" });
  await setDoc(doc(db, "policies/p1"), { farmer_profile_id: "f1" });
});
const anon = env.unauthenticatedContext().firestore();
const farmer = env.authenticatedContext("f1").firestore();
const other = env.authenticatedContext("f2").firestore();
const old = env.authenticatedContext("old").firestore();
const insurer = env.authenticatedContext("ins", { role: "insurer" }).firestore();
const auditor = env.authenticatedContext("aud", { role: "auditor" }).firestore();
let n = 0, bad = 0;
async function t(name, p) { n++; try { await p; console.log("ok  ", name); } catch (e) { bad++; console.log("FAIL", name, e.message); } }

await t("anon cannot read claims", assertFails(getDoc(doc(anon, "claims/c1"))));
await t("anon cannot list claims", assertFails(getDocs(collection(anon, "claims"))));
await t("farmer cannot read claims", assertFails(getDoc(doc(farmer, "claims/c1"))));
await t("insurer cannot read claims from browser", assertFails(getDoc(doc(insurer, "claims/c1"))));
await t("insurer cannot write payments", assertFails(setDoc(doc(insurer, "payments/c1"), { status: "PAID" })));
await t("user creates own profile", assertSucceeds(setDoc(doc(farmer, "users/f1"), { full_name: "F", email: "f@x" })));
await t("user cannot self-assign role on create", assertFails(setDoc(doc(other, "users/f2"), { full_name: "X", role: "admin" })));
await t("user cannot add role on update", assertFails(setDoc(doc(farmer, "users/f1"), { role: "admin" }, { merge: true })));
await t("legacy doc with role: name edit still ok", assertSucceeds(updateDoc(doc(old, "users/old"), { full_name: "New" })));
await t("legacy doc with role: cannot change role", assertFails(updateDoc(doc(old, "users/old"), { role: "insurer" })));
await t("cannot write someone else's users doc", assertFails(setDoc(doc(farmer, "users/f2"), { full_name: "x" })));
await t("farmer reads own farm", assertSucceeds(getDoc(doc(farmer, "farms/farmA"))));
await t("other farmer cannot read farm", assertFails(getDoc(doc(other, "farms/farmA"))));
await t("farmer cannot write farm", assertFails(setDoc(doc(farmer, "farms/farmA"), { farmer_uid: "f1", x: 1 })));
await t("farmer reads own policy", assertSucceeds(getDoc(doc(farmer, "policies/p1"))));
await t("other farmer cannot read policy", assertFails(getDoc(doc(other, "policies/p1"))));
await t("farmer cannot write policy", assertFails(setDoc(doc(farmer, "policies/p1"), { sum_insured: 1e9 }, { merge: true })));
await t("insurer can write policy", assertSucceeds(setDoc(doc(insurer, "policies/p2"), { farmer_profile_id: "f2" })));
await t("auditor cannot write policy", assertFails(setDoc(doc(auditor, "policies/p3"), { a: 1 })));
await t("auditor reads farms", assertSucceeds(getDoc(doc(auditor, "farms/farmA"))));
await t("farmer creates own farmer_profile", assertSucceeds(setDoc(doc(env.authenticatedContext("f3").firestore(), "farmer_profiles/f3"), { firebase_uid: "f3", phone: null })));
await t("cannot create profile for another uid", assertFails(setDoc(doc(farmer, "farmer_profiles/f9"), { firebase_uid: "f1" })));
await t("farmer sets own farmers doc name", assertSucceeds(setDoc(doc(farmer, "farmers/f1"), { farmer_id: "f1", farmer_uid: "f1", email: "f@x", full_name: "F", updated_at: "t" }, { merge: true })));
await t("farmer cannot set farm_ids", assertFails(setDoc(doc(farmer, "farmers/f1"), { farm_ids: ["x"] }, { merge: true })));
await t("anything else denied", assertFails(setDoc(doc(insurer, "role_changes/x"), { a: 1 })));
await env.cleanup();
console.log(`${n - bad}/${n} rules checks passed`);
process.exit(bad ? 1 : 0);
