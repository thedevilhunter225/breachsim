"use client";

import clsx from "clsx";
import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { useSession } from "@/components/session-provider";

/** Sends visitors to sign in, or straight to the dashboard when a session already exists. */
export function ConsoleLink({
  className,
  signedOutLabel = "Sign in",
  signedInLabel = "Open dashboard",
  arrow = true,
}: {
  className?: string;
  signedOutLabel?: string;
  signedInLabel?: string;
  arrow?: boolean;
}) {
  const { ready, session } = useSession();
  const signedIn = ready && Boolean(session);

  return (
    <Link href={signedIn ? "/dashboard" : "/login"} className={clsx("group", className)}>
      <span>{signedIn ? signedInLabel : signedOutLabel}</span>
      {arrow ? (
        <ArrowRight size={16} strokeWidth={2.25} aria-hidden="true" className="transition-transform duration-300 group-hover:translate-x-0.5" />
      ) : null}
    </Link>
  );
}
