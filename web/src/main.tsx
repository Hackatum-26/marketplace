import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";

import { CharityPage } from "./pages/Charity";
import { DealerPage } from "./pages/Dealer";
import { LandingPage } from "./pages/Landing";
import { Layout } from "./pages/Layout";
import { LoginPage } from "./pages/Login";
import { OnboardingPage } from "./pages/Onboarding";
import { SessionProvider } from "./session";
import "@fontsource/barlow-semi-condensed/latin-600.css";
import "@fontsource/source-sans-3/latin-400.css";
import "@fontsource/source-sans-3/latin-600.css";
import "./styles.css";

const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  { path: "/", element: <LandingPage /> },
  { path: "/start", element: <OnboardingPage /> },
  {
    element: <Layout />,
    children: [
      { path: "/charity", element: <CharityPage /> },
      { path: "/dealer", element: <DealerPage /> },
    ],
  },
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <SessionProvider>
      <RouterProvider router={router} />
    </SessionProvider>
  </StrictMode>,
);
