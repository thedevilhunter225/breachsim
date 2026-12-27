import type { Metadata, Viewport } from "next";

import { LandingPage } from "@/components/landing/landing-page";
import "@/styles/landing.css";

const description =
  "BreachSim helps teams assess phishing risk across email, QR codes and SMS, then match training to employee responses. SMS requires a connected provider.";

export const metadata: Metadata = {
  title: { absolute: "BreachSim | Human Risk Intelligence" },
  description,
  openGraph: {
    title: "BreachSim | Find the click before the attacker does",
    description,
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
