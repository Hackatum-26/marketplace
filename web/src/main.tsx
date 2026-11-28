import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";

import { CharityPage } from "./pages/Charity";
import { DealerPage } from "./pages/Dealer";
import { Home, Layout } from "./pages/Layout";
import { LoginPage } from "./pages/Login";
import { SessionProvider } from "./session";
import "./styles.css";

const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  { path: "/", element: <Home /> },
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
