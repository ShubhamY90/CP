import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "../contexts/AuthContext";
import Navbar from "../features/shared/Navbar";
import AppRoutes from "./routes";
import { LanguageProvider } from "../i18n";
import { TourProvider } from "../features/tour/TourProvider";
import ChatBubble from "../features/chat/ChatBubble";
import SectionTabs from "../features/shared/SectionTabs";

export default function App() {
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <LanguageProvider>
      <AuthProvider>
      <TourProvider>
        <div className="min-h-screen flex flex-col">
          <Navbar />
          <main className="flex-1">
            <SectionTabs />
            <AppRoutes />
          </main>
          <ChatBubble />
        </div>
      </TourProvider>
      </AuthProvider>
      </LanguageProvider>
    </BrowserRouter>
  );
}
