import QtQuick
import Quickshell.Io
import "UsageModel.js" as UsageModel

Item {
  id: root

  property var internalSnapshot: UsageModel.emptySnapshot()
  property string stdoutText: ""
  property string stderrText: ""
  property bool activeRun: false
  property int processExitCode: 0
  property bool processExited: false
  property bool stdoutFinished: false
  property bool stderrFinished: false

  readonly property var snapshot: internalSnapshot
  readonly property var rows: internalSnapshot.providers
  readonly property bool refreshing: root.activeRun

  IpcHandler {
    target: "iam4x.codexbar.service"
    function status(): string {
      return JSON.stringify({ state: root.snapshot.state, message: root.snapshot.message,
        providers: root.rows.map(function(row) { return row.provider }), refreshing: root.refreshing })
    }
    function refresh(): void { root.refresh() }
  }

  function refresh() {
    if (root.activeRun || usageProcess.running) return

    activeRun = true
    processExited = false
    stdoutFinished = false
    stderrFinished = false
    processExitCode = 0
    stdoutText = ""
    stderrText = ""
    internalSnapshot = UsageModel.loadingSnapshot(internalSnapshot, Date.now())
    watchdog.restart()
    usageProcess.running = true
  }

  function maybeFinish() {
    if (!activeRun || !processExited || !stdoutFinished || !stderrFinished) return
    finishRefresh(processExitCode, "")
  }

  function finishRefresh(exitCode, failure) {
    if (!activeRun) return
    activeRun = false
    watchdog.stop()
    internalSnapshot = UsageModel.fromProcessResult(internalSnapshot, exitCode, stdoutText, failure || stderrText, Date.now())
  }

  Timer {
    interval: 300000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  Timer {
    id: watchdog
    // CodexBar's Claude CLI fallback alone takes ~55s on Linux.
    interval: 120000
    repeat: false
    onTriggered: {
      if (!root.activeRun) return
      root.finishRefresh(124, "CodexBar did not respond within " + Math.round(interval / 1000) + " seconds.")
      usageProcess.running = false
    }
  }

  Process {
    id: usageProcess
    command: ["python3", decodeURIComponent(String(Qt.resolvedUrl("scripts/fetch-usage.py")).replace(/^file:\/\//, ""))]

    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.stdoutText = String(text || "")
        root.stdoutFinished = true
        root.maybeFinish()
      }
    }

    stderr: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.stderrText = String(text || "")
        root.stderrFinished = true
        root.maybeFinish()
      }
    }

    onExited: function(exitCode) {
      root.processExitCode = exitCode
      root.processExited = true
      root.maybeFinish()
    }
  }

  Component.onCompleted: root.refresh()
}
