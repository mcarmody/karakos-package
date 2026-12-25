import "./logins.css";

/** The login screens sit in the dashboard's shell, with their tokens mapped onto its theme. */
export default function LoginsLayout({ children }: { children: React.ReactNode }) {
  return <div className="logins-scope">{children}</div>;
}
