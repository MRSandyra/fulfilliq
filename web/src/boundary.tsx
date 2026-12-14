import { Component, type ReactNode } from "react";

export class ErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    /* Do not log order payloads or notes. */
  }
  render() {
    return this.state.failed ? (
      <main className="failure" role="alert">
        <h1>Tampilan tidak dapat dibaca</h1>
        <p>
          Data belum dapat ditampilkan dengan aman. Muat ulang untuk mencoba
          kembali.
        </p>
        <button onClick={() => window.location.reload()}>Muat ulang</button>
      </main>
    ) : (
      this.props.children
    );
  }
}
