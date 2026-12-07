import type { Metadata, Viewport } from "next";

import { LandingPage } from "@/components/landing/landing-page";
import "@/styles/landing.css";

export const metadata: Metadata = {
  title: { absolute: "BreachSim | Human Risk Intelligence" },
  description:
    "Authorized phishing simulation through your own mailbox, per-person human risk scoring and adaptive awareness training, with no credential capture.",
  openGraph: {
    title: "BreachSim | Find the click before the attacker does",
    description:
      "Authorized email and QR phishing simulations, human risk intelligence and adaptive training, built so the simulation can never become the attack.",
    type: "website",
    siteName: "BreachSim",
  },
};

export const viewport: Viewport = {
  themeColor: "#040a18",
};

export default function HomePage() {
  return <LandingPage />;
}
