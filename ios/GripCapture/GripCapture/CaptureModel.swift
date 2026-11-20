//
//  CaptureModel.swift
//  GripCapture
//
//  Shared state between the camera (ARKit) and the SwiftUI screen, plus the
//  capture flow: live -> recording (2 s) -> mark the pen -> results.
//

import CoreGraphics
import Foundation
import Observation

enum CapturePhase: Equatable {
    case live          // camera running, showing hand points
    case recording     // collecting frames while the hand holds still
    case markingPen    // video frozen; therapist taps the two pen ends
    case results       // measurements shown
    case sweeping      // 3D sweep: phone arcs around the still hand
    case sweepDone     // 3D sweep recorded
}

enum CaptureMode: String, CaseIterable, Identifiable {
    case quick = "Quick (2D)"
    case sweep = "3D sweep"
    var id: String { rawValue }
}

@Observable
final class CaptureModel {
    // MARK: Live camera status
    /// Human-readable ARKit tracking status, e.g. "Tracking" or "Moving too fast".
    var trackingStatus: String = "Starting…"
    /// True when ARKit knows where the phone is in space (needed later for the 3D sweep).
    var isTrackingGood: Bool = false
    /// How many camera frames per second ARKit is delivering.
    var framesPerSecond: Int = 0
    /// Latest detected hand, in screen coordinates (nil = no hand in view).
    var hand: HandPose?

    // MARK: Capture flow
    var mode: CaptureMode = .quick
    var phase: CapturePhase = .live
    /// How long to collect frames for one capture.
    static let recordingSeconds: Double = 2
    private var samples: [HandPose] = []
    /// Every tracking result during the recording, including frames with no hand.
    private var recordedFrames = 0
    /// The steadied hand from the capture, with per-joint reliability.
    var captured: SteadyHand?
    var penTip: CGPoint?
    var penEnd: CGPoint?
    var penLengthText: String = "140"
    var measurements: [FingerMeasurement] = []
    /// The exported JSON file for the current results (shared with the share sheet).
    var exportURL: URL?
    var errorMessage: String?

    // MARK: Sending to the Mac backend
    enum UploadState: Equatable {
        case idle
        case sending
        case done(String)     // summary to show
        case failed(String)   // error to show
    }
    var uploadState: UploadState = .idle
    /// The Mac's address on the Wi-Fi (printed by `python -m backend.main`). Remembered between launches.
    var serverAddress: String = UserDefaults.standard.string(forKey: "serverAddress") ?? "" {
        didSet { UserDefaults.standard.set(serverAddress, forKey: "serverAddress") }
    }

    func sendToMac() {
        guard let exportURL else { return }
        uploadState = .sending
        let address = serverAddress
        Task {
            do {
                let result = try await Uploader.upload(fileURL: exportURL, to: address)
                var summary = "Grip ready: \(Int(result.gripLengthMM.rounded())) mm long, "
                    + "\(result.measured.count) of 3 fingers measured."
                if !result.estimated.isEmpty {
                    summary += " Estimated: \(result.estimated.joined(separator: ", "))."
                }
                if !result.problems.isEmpty {
                    summary += " Design problems: \(result.problems.joined(separator: "; "))"
                }
                uploadState = .done(summary)
            } catch {
                uploadState = .failed(error.localizedDescription)
            }
        }
    }

    /// The camera is paused (frozen on the last frame) while marking and viewing results.
    var isFrozen: Bool { phase == .markingPen || phase == .results }

    // MARK: Ready-to-capture check (live)

    /// Key points (each finger's tip and last knuckle) not confidently visible right now.
    var missingKeyJoints: [Joint] {
        guard let hand else { return Measurements.keyJoints }
        return Measurements.keyJoints.filter {
            (hand.joints[$0]?.confidence ?? 0) < HandPose.goodConfidence
        }
    }

    var isReadyToCapture: Bool { hand != nil && missingKeyJoints.isEmpty }

    var missingDescription: String {
        missingKeyJoints.map(Measurements.label).joined(separator: ", ")
    }

    // MARK: Flow

    /// Called for every hand-tracking result.
    func receive(_ pose: HandPose?) {
        hand = pose
        if phase == .recording {
            recordedFrames += 1
            if let pose { samples.append(pose) }
        }
        if phase == .sweeping, let pose, let camera = pose.camera {
            sweepFrames.append(pose)
            sweepCoverage.add(camera)
        }
    }

    // MARK: 3D sweep (step 1: recording)

    /// How far around the hand the phone should move, degrees.
    static let sweepTargetDegrees: Double = 30
    /// Stop automatically after this long.
    static let sweepMaxSeconds: Double = 8
    private(set) var sweepFrames: [HandPose] = []
    private(set) var sweepCoverage = SweepCoverage()
    var sweepExportURL: URL?

    var sweepProgress: Double { min(1, sweepCoverage.degrees / Self.sweepTargetDegrees) }
    var sweepIsEnough: Bool { sweepCoverage.degrees >= Self.sweepTargetDegrees }

    func startSweep() {
        sweepFrames = []
        sweepCoverage = SweepCoverage()
        sweepExportURL = nil
        errorMessage = nil
        phase = .sweeping
        Task {
            try? await Task.sleep(for: .seconds(Self.sweepMaxSeconds))
            if phase == .sweeping { finishSweep() }
        }
    }

    func finishSweep() {
        guard phase == .sweeping else { return }
        guard sweepFrames.count >= 10 else {
            errorMessage = "Only \(sweepFrames.count) frames had a hand in them. Try again, moving slower."
            phase = .live
            return
        }
        do {
            sweepExportURL = try SweepFile(frames: sweepFrames, coverageDeg: sweepCoverage.degrees).write()
        } catch {
            errorMessage = "Couldn't save the sweep: \(error.localizedDescription)"
        }
        phase = .sweepDone
    }

    /// Average number of confident points per recorded frame (a rough quality signal).
    var sweepAveragePoints: Double {
        guard !sweepFrames.isEmpty else { return 0 }
        return Double(sweepFrames.map(\.goodPointCount).reduce(0, +)) / Double(sweepFrames.count)
    }

    func startRecording() {
        samples = []
        recordedFrames = 0
        errorMessage = nil
        phase = .recording
        Task {
            try? await Task.sleep(for: .seconds(Self.recordingSeconds))
            finishRecording()
        }
    }

    private func finishRecording() {
        guard phase == .recording else { return }
        guard recordedFrames >= 5,
              let steady = HandPose.steady(samples, totalFrames: recordedFrames) else {
            errorMessage = "Couldn't see the hand clearly. Try again."
            phase = .live
            return
        }
        captured = steady
        penTip = nil
        penEnd = nil
        phase = .markingPen
    }

    /// First tap = pen's writing tip, second = other end, a third tap starts over.
    func tap(at point: CGPoint) {
        guard phase == .markingPen else { return }
        if penTip == nil {
            penTip = point
        } else if penEnd == nil {
            penEnd = point
        } else {
            penTip = point
            penEnd = nil
        }
    }

    var penInstruction: String {
        if penTip == nil { return "Touch and slide: put the crosshair on the pen's writing tip, then let go" }
        if penEnd == nil { return "Now put the crosshair on the other end of the pen" }
        return "Enter the pen's length, then Measure.\nPlace again to redo the pen."
    }

    func measure() {
        guard let captured, let tip = penTip, let end = penEnd,
              let length = Double(penLengthText.replacingOccurrences(of: ",", with: ".")),
              length > 0 else {
            errorMessage = "Mark both pen ends and enter the length in mm."
            return
        }
        measurements = Measurements.compute(steady: captured, penTip: tip, penEnd: end, penLengthMM: length)
        errorMessage = measurements.isEmpty ? "The pen taps are too close together. Redo them." : nil
        guard !measurements.isEmpty else { return }

        // Save the export file now, so the Export button can share it right away.
        exportURL = nil
        uploadState = .idle
        if let file = CaptureExport.make(steady: captured, penTip: tip, penEnd: end,
                                         penLengthMM: length, measurements: measurements) {
            do {
                exportURL = try CaptureExport.write(file)
            } catch {
                errorMessage = "Couldn't save the export file: \(error.localizedDescription)"
            }
        }
        phase = .results
    }

    var measuredCount: Int { measurements.filter { $0.source == .measured }.count }

    func retake() {
        samples = []
        recordedFrames = 0
        captured = nil
        penTip = nil
        penEnd = nil
        measurements = []
        exportURL = nil
        uploadState = .idle
        sweepFrames = []
        sweepCoverage = SweepCoverage()
        sweepExportURL = nil
        errorMessage = nil
        phase = .live
    }
}
