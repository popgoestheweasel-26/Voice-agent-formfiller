import { Component, type ErrorInfo, type ReactNode } from "react";
import { endMeeting, isRecording } from "../meeting/meetingRecorder";

/**
 * Keeps a display error inside one panel from blanking the whole page. For the meeting panel
 * this matters most: the recording runs outside React and carries on, so the user must still
 * be able to see that and end it.
 */
export class PanelErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("panel error", error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    const recording = isRecording();
    return (
      <div className="m-6 rounded-md bg-amber-50 p-4 text-sm text-amber-900" role="alert">
        <p className="font-medium">This panel could not be shown{recording ? ", but the recording is still running" : ""}.</p>
        <p className="mt-1 text-xs">{this.state.error.message}</p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            onClick={() => this.setState({ error: null })}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
          >
            Show it again
          </button>
          {recording && (
            <button
              onClick={() => { endMeeting(); this.setState({ error: null }); }}
              className="rounded-md bg-white px-3 py-1.5 text-xs font-medium ring-1 ring-amber-200 hover:bg-amber-100"
            >
              End meeting &amp; summarise
            </button>
          )}
        </div>
      </div>
    );
  }
}
