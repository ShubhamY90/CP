import {
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  signOut as firebaseSignOut,
  User as FirebaseUser,
} from "firebase/auth";
import {
  doc,
  getDoc,
  setDoc,
  serverTimestamp,
} from "firebase/firestore";
import { auth, db } from "../config/firebase";

export type UserRole = "farmer" | "insurer" | "auditor" | "admin";

export interface UserOut {
  id: string;
  email: string;
  full_name: string | null;
  role: UserRole;
  is_active: boolean;
  created_at?: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  role: UserRole;
  user_id: string;
  full_name: string | null;
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name?: string;
}

const ROLES: UserRole[] = ["farmer", "insurer", "auditor", "admin"];

/**
 * The role is a Firebase custom claim that only the backend (Admin SDK) can set. It is read from the
 * ID token, never from a Firestore doc the browser can write. `refresh` fetches a fresh token so a
 * role granted since the last sign-in shows up.
 */
export async function roleFromToken(user: FirebaseUser, refresh = false): Promise<UserRole> {
  const result = await user.getIdTokenResult(refresh);
  const role = result.claims.role as UserRole | undefined;
  return role && ROLES.includes(role) ? role : "farmer";
}

export interface LoginPayload {
  email: string;
  password: string;
}


/**
 * Ensures a user document exists in Firestore.
 */
/** Make sure farmers/{uid} exists for farmer accounts (merge: never wipes farm_ids). */
async function ensureFarmerDoc(user: FirebaseUser, role: string, fullName?: string | null): Promise<void> {
  if (role !== "farmer") return;
  try {
    // Farmer profile (read by the backend by firebase_uid) — created up front so
    // saving a farm never fails with "Farmer profile not found".
    const profRef = doc(db, "farmer_profiles", user.uid);
    if (!(await getDoc(profRef)).exists()) {
      await setDoc(profRef, {
        firebase_uid: user.uid,
        phone: null,
        address: null,
        district: null,
        state: null,
        created_at: serverTimestamp(),
      });
    }
    await setDoc(doc(db, "farmers", user.uid), {
      farmer_id: user.uid,
      farmer_uid: user.uid,
      email: user.email,
      full_name: fullName || user.displayName || null,
      updated_at: serverTimestamp(),
    }, { merge: true });
  } catch (err) {
    console.warn("[farmers] could not create farmers doc", err);
  }
}

async function syncUserProfile(user: FirebaseUser, fullName?: string | null, refresh = false): Promise<UserOut> {
  const role = await roleFromToken(user, refresh);
  const baseProfile: UserOut = {
    id: user.uid,
    email: user.email || "",
    full_name: fullName || user.displayName || null,
    role,
    is_active: true,
  };

  try {
    const userRef = doc(db, "users", user.uid);
    const snap = await getDoc(userRef);

    if (snap.exists()) {
      const data = snap.data();
      await ensureFarmerDoc(user, role, data.full_name || fullName);
      return {
        ...baseProfile,
        email: user.email || data.email,
        full_name: data.full_name || baseProfile.full_name,
        is_active: data.is_active !== undefined ? data.is_active : true,
        created_at: data.created_at ? data.created_at.toString() : undefined,
      };
    }

    // Profile fields only: the Firestore rules refuse any write that sets a role.
    await setDoc(userRef, {
      uid: user.uid,
      email: user.email,
      full_name: fullName || user.displayName || null,
      is_active: true,
      created_at: serverTimestamp(),
    }, { merge: true });
    await ensureFarmerDoc(user, role, fullName);
  } catch (err: any) {
    console.warn("Firestore unavailable, using Auth-only profile:", err?.message);
  }

  return baseProfile;
}

export const authApi = {
  /**
   * Register a new user in Firebase Auth and store profile in Firestore.
   */
  register: async (payload: RegisterPayload): Promise<UserOut> => {
    try {
      const cred = await createUserWithEmailAndPassword(auth, payload.email, payload.password);
      // Every new account is a farmer; staff roles are granted by an admin on the server.
      const profile = await syncUserProfile(cred.user, payload.full_name);

      return profile;
    } catch (err: any) {
      if (err.code === "auth/email-already-in-use") {
        throw new Error("Email is already registered. Please sign in instead.");
      } else if (err.code === "auth/weak-password") {
        throw new Error("Password should be at least 6 characters.");
      } else if (err.code === "auth/operation-not-allowed") {
        throw new Error(
          "Email/Password authentication is not enabled in Firebase Console. Enable it in Authentication > Sign-in method."
        );
      }
      throw new Error(err.message || "Failed to create account");
    }
  },

  /**
   * Sign in using Firebase Auth, then retrieve profile from Firestore.
   * If a demo account does not exist in Firebase Auth yet, it auto-registers it.
   */
  login: async (payload: LoginPayload): Promise<TokenResponse> => {
    let cred;
    try {
      cred = await signInWithEmailAndPassword(auth, payload.email, payload.password);
    } catch (err: any) {
      if (err.code === "auth/operation-not-allowed") {
        throw new Error(
          "Email/Password authentication is not enabled in your Firebase project. Please enable it in Firebase Console > Authentication > Sign-in method."
        );
      } else if (err.code === "auth/invalid-credential" || err.code === "auth/wrong-password" || err.code === "auth/user-not-found") {
        throw new Error("Invalid email or password.");
      }
      throw new Error(err.message || "Login failed");
    }

    const userProfile = await syncUserProfile(cred.user, null, true);
    const token = await cred.user.getIdToken();

    return {
      access_token: token,
      token_type: "bearer",
      role: userProfile.role,
      user_id: userProfile.id,
      full_name: userProfile.full_name,
    };
  },

  /**
   * Get current authenticated user profile from Firestore.
   */
  me: async (): Promise<UserOut> => {
    const current = auth.currentUser;
    if (!current) {
      throw new Error("Not authenticated");
    }
    return await syncUserProfile(current);
  },

  /**
   * Sign out from Firebase.
   */
  logout: async (): Promise<void> => {
    await firebaseSignOut(auth);
  },
};
