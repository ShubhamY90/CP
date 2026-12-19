import React, { createContext, useEffect, useState } from "react";
import { onAuthStateChanged, User as FirebaseUser } from "firebase/auth";
import { doc, getDoc } from "firebase/firestore";
import { auth, db } from "../config/firebase";
import { authApi, roleFromToken, UserOut, UserRole, RegisterPayload } from "../api/auth";

interface AuthContextValue {
  user: UserOut | null;
  token: string | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<UserRole>;
  register: (data: RegisterPayload) => Promise<UserRole>;
  logout: () => void;
}

export const AuthContext = createContext<AuthContextValue>({} as AuthContextValue);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserOut | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    // Listen to Firebase Auth state
    const unsubscribe = onAuthStateChanged(auth, async (firebaseUser: FirebaseUser | null) => {
      if (firebaseUser) {
        try {
          // The role is a custom claim in the token (set only by the backend), never a Firestore field.
          // Refreshing here also picks up a role an admin granted since the last sign-in.
          const resolvedRole: UserRole = await roleFromToken(firebaseUser, true);
          const idToken = await firebaseUser.getIdToken();
          localStorage.setItem("pt_token", idToken);
          setToken(idToken);
          let profile: UserOut = {
            id: firebaseUser.uid,
            email: firebaseUser.email || "",
            full_name: firebaseUser.displayName || null,
            role: resolvedRole,
            is_active: true,
          };
          try {
            const snap = await getDoc(doc(db, "users", firebaseUser.uid));
            if (snap.exists()) {
              const data = snap.data();
              profile = {
                ...profile,
                email: firebaseUser.email || data.email,
                full_name: data.full_name || profile.full_name,
                is_active: data.is_active !== undefined ? data.is_active : true,
                created_at: data.created_at ? data.created_at.toString() : undefined,
              };
            }
          } catch (firestoreErr: any) {
            console.warn("Firestore unavailable, using Auth-only profile:", firestoreErr?.message);
          }
          setUser(profile);
        } catch (err) {
          console.error("Auth state error:", err);
          setUser(null);
          setToken(null);
          localStorage.removeItem("pt_token");
        }
      } else {
        setUser(null);
        setToken(null);
        localStorage.removeItem("pt_token");
      }
      setLoading(false);
    });

    return () => unsubscribe();
  }, []);

  async function login(email: string, password: string): Promise<UserRole> {
    const res = await authApi.login({ email, password });
    localStorage.setItem("pt_token", res.access_token);
    setToken(res.access_token);
    return res.role;
  }

  async function register(data: RegisterPayload): Promise<UserRole> {
    const profile = await authApi.register(data);
    return profile.role;
  }

  async function logout() {
    await authApi.logout();
    localStorage.removeItem("pt_token");
    setToken(null);
    setUser(null);
  }

  return (
    <AuthContext.Provider value={{ user, token, loading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

