// Read-only fallbacks for when the backend is unreachable. The browser never writes farms,
// farmers or policies: the backend does, and firestore.rules refuse client writes to them.
import {
  collection,
  getDocs,
  query,
  where,
} from "firebase/firestore";
import { db } from "../config/firebase";
import type {
  PolicyOut,
  FarmerSummary,
  FarmOut,
  CropOut,
} from "./registry";

// ── Policies ──────────────────────────────────────────────────────────────────

export async function getPoliciesFromFirestore(farmerId?: string | number): Promise<PolicyOut[]> {
  const colRef = collection(db, "policies");
  let q = colRef;
  if (farmerId !== undefined) {
    q = query(colRef, where("farmer_profile_id", "==", String(farmerId))) as any;
  }
  const snap = await getDocs(q);
  const results: PolicyOut[] = [];
  snap.forEach((d) => {
    const data = d.data();
    results.push({
      // Ids are Firestore document ids (strings); never coerce them to numbers.
      id: d.id,
      policy_number: data.policy_number || d.id,
      farm_id: String(data.farm_id ?? ""),
      farmer_profile_id: String(data.farmer_profile_id ?? ""),
      insurer_firebase_uid: String(data.insurer_firebase_uid ?? ""),
      coverage_start: data.coverage_start || "",
      coverage_end: data.coverage_end || "",
      sum_insured: Number(data.sum_insured) || 0,
      rainfall_trigger_mm: data.rainfall_trigger_mm != null ? Number(data.rainfall_trigger_mm) : null,
      rainfall_max_payout_mm: data.rainfall_max_payout_mm != null ? Number(data.rainfall_max_payout_mm) : null,
      flood_trigger_level: data.flood_trigger_level != null ? Number(data.flood_trigger_level) : null,
      payout_limit: data.payout_limit != null ? Number(data.payout_limit) : null,
      status: data.status || "active",
      created_at: data.created_at ? String(data.created_at) : new Date().toISOString(),
    });
  });
  return results;
}

// ── Farmers ───────────────────────────────────────────────────────────────────

export async function getFarmersFromFirestore(queryStr?: string): Promise<FarmerSummary[]> {
  const snap = await getDocs(collection(db, "farmers"));
  let results: FarmerSummary[] = [];
  snap.forEach((d) => {
    const data = d.data();
    results.push({
      // Ids are Firestore strings (e.g. "ArTG2…"); never coerce them to numbers.
      id: data.profile_id ?? data.id ?? d.id,
      user_id: Number(data.user_id) || 1,
      full_name: data.full_name || "Farmer",
      email: data.email || "",
      phone: data.phone || null,
      district: data.district || null,
      state: data.state || null,
      farm_count: Array.isArray(data.farm_ids) ? data.farm_ids.length : Number(data.farm_count) || 0,
      policy_count: Number(data.policy_count) || 0,
    });
  });

  if (queryStr && queryStr.trim()) {
    const lower = queryStr.toLowerCase().trim();
    results = results.filter(
      (f) =>
        f.full_name.toLowerCase().includes(lower) ||
        f.email.toLowerCase().includes(lower) ||
        (f.district && f.district.toLowerCase().includes(lower))
    );
  }
  return results;
}

// ── Farms ─────────────────────────────────────────────────────────────────────

export async function getFarmsFromFirestore(farmerProfileId?: string | number): Promise<FarmOut[]> {
  const colRef = collection(db, "farms");
  let q = colRef;
  if (farmerProfileId !== undefined) {
    q = query(colRef, where("farmer_profile_id", "==", String(farmerProfileId))) as any;
  }
  const snap = await getDocs(q);
  const results: FarmOut[] = [];
  snap.forEach((d) => {
    const data = d.data();
    results.push({
      id: d.id,
      farmer_profile_id: String(data.farmer_profile_id ?? ""),
      name: data.name || "Farm Plot",
      area_hectares: data.area_hectares != null ? Number(data.area_hectares) : null,
      latitude: data.latitude != null ? Number(data.latitude) : null,
      longitude: data.longitude != null ? Number(data.longitude) : null,
      boundary_geojson: data.boundary_geojson || null,
      created_at: data.created_at ? String(data.created_at) : new Date().toISOString(),
      crops: (data.crops as CropOut[]) || [],
    });
  });
  return results;
}
