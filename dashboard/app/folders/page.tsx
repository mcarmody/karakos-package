import type { Metadata } from "next";
import FoldersScreen from "./FoldersScreen";
import "./folders.css";

export const metadata: Metadata = { title: "Shared folders · Karakos" };
export const dynamic = "force-dynamic";

/** /folders: what the virtual machine can open on the owner's computer. */
export default function FoldersPage() {
  return <FoldersScreen assistantName={(process.env.SYSTEM_NAME || "").trim()} />;
}
