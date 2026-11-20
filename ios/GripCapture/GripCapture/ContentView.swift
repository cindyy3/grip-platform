//
//  ContentView.swift
//  GripCapture
//
//  Created by Cindy Yang on 11/19/26.
//

import SwiftUI

struct ContentView: View {
    @State private var model = CaptureModel()

    var body: some View {
        ZStack {
            CameraView(model: model, isFrozen: model.isFrozen)
                .ignoresSafeArea()

            // While frozen, show the steadied capture instead of the live points.
            // This view also handles placing the pen ends (same coordinates as the drawing).
            HandOverlay(hand: model.isFrozen ? model.captured?.pose : model.hand,
                        penTip: model.penTip,
                        penEnd: model.penEnd,
                        isPlacing: model.phase == .markingPen,
                        onPlace: { point in model.tap(at: point) })
                .ignoresSafeArea()

            VStack {
                statusBar
                Spacer()
                bottomPanel
            }
            .padding()
        }
    }

    // MARK: Top: ARKit tracking state, hand points, frame rate
    private var statusBar: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(model.isTrackingGood ? Color.green : Color.orange)
                .frame(width: 10, height: 10)
            Text(model.trackingStatus)
            Spacer()
            Text(handStatus)
                .monospacedDigit()
            Text("\(model.framesPerSecond) fps")
                .monospacedDigit()
        }
        .font(.footnote.weight(.medium))
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(.ultraThinMaterial, in: Capsule())
    }

    private var handStatus: String {
        if model.isFrozen { return "Frozen" }
        guard let hand = model.hand else { return "No hand" }
        return "\(hand.goodPointCount)/21 pts"
    }

    // MARK: Bottom: controls for each step
    private var bottomPanel: some View {
        VStack(spacing: 12) {
            if let error = model.errorMessage {
                Text(error)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .multilineTextAlignment(.center)
            }

            switch model.phase {
            case .live:
                Picker("Mode", selection: $model.mode) {
                    ForEach(CaptureMode.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                if model.mode == .sweep {
                    sweepStartControls
                } else {
                    quickCaptureControls
                }

            case .sweeping:
                sweepingControls

            case .sweepDone:
                sweepDoneControls

            case .recording:
                ProgressView("Hold still…")

            case .markingPen:
                markingPenControls

            case .results:
                resultsControls
            }
        }
        .padding()
        .frame(maxWidth: .infinity)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 20))
    }

    // MARK: Quick (2D) capture

    @ViewBuilder
    private var quickCaptureControls: some View {
        liveGuidance
        Button("Capture") { model.startRecording() }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(!model.isReadyToCapture)
        if model.hand != nil && !model.isReadyToCapture {
            Button("Capture anyway (hidden fingers will be estimated)") {
                model.startRecording()
            }
            .font(.footnote)
        }
    }

    // MARK: Pen marking + results (quick mode)

    @ViewBuilder
    private var markingPenControls: some View {
        Text(model.penInstruction)
            .font(.callout.weight(.medium))
            .multilineTextAlignment(.center)
        if model.penEnd != nil {
            HStack {
                Text("Pen length")
                TextField("mm", text: $model.penLengthText)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 80)
                Text("mm")
            }
            Button("Measure") { model.measure() }
                .buttonStyle(.borderedProminent)
        }
        Button("Retake") { model.retake() }
    }

    @ViewBuilder
    private var resultsControls: some View {
        ForEach(model.measurements) { m in
            resultRow(m)
        }
        Text("\(model.measuredCount) of \(model.measurements.count) fingers measured. Heights are from the pen's writing tip; tilt is as the camera sees it. Estimated = default value.")
            .font(.caption)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
        if model.exportURL != nil {
            sendToMacControls
        }
        HStack {
            Button("Retake") { model.retake() }
                .buttonStyle(.bordered)
            if let url = model.exportURL {
                ShareLink(item: url,
                          preview: SharePreview("Grip capture",
                                                image: Image(systemName: "hand.raised"))) {
                    Label("Export", systemImage: "square.and.arrow.up")
                }
                .buttonStyle(.bordered)
            }
        }
    }

    // MARK: 3D sweep (step 1: recording)

    @ViewBuilder
    private var sweepStartControls: some View {
        Text("Hold the hand still. Press Start, then slowly move the phone in an arc around the hand (about \(Int(CaptureModel.sweepTargetDegrees))°), keeping the hand in view.")
            .font(.footnote)
            .multilineTextAlignment(.center)
        Button("Start sweep") { model.startSweep() }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(model.hand == nil)
    }

    @ViewBuilder
    private var sweepingControls: some View {
        ProgressView(value: model.sweepProgress)
            .tint(model.sweepIsEnough ? .green : .blue)
        Text("Swept \(Int(model.sweepCoverage.degrees.rounded()))° of \(Int(CaptureModel.sweepTargetDegrees))° · \(model.sweepFrames.count) frames")
            .font(.footnote)
            .monospacedDigit()
        if !model.isTrackingGood {
            Text("Tracking is limited: move slower, keep more of the room in view")
                .font(.caption)
                .foregroundStyle(.orange)
        }
        if model.hand == nil {
            Text("Hand not in view")
                .font(.caption)
                .foregroundStyle(.orange)
        }
        HStack {
            Button("Cancel") { model.retake() }
                .buttonStyle(.bordered)
            Button("Done") { model.finishSweep() }
                .buttonStyle(.borderedProminent)
                .disabled(!model.sweepIsEnough)
        }
    }

    @ViewBuilder
    private var sweepDoneControls: some View {
        Text("Recorded \(model.sweepFrames.count) frames covering \(Int(model.sweepCoverage.degrees.rounded()))°, about \(model.sweepAveragePoints, specifier: "%.0f") confident hand points per frame.")
            .font(.footnote)
            .multilineTextAlignment(.center)
        Text("3D measurement comes in the next step. For now, export the raw sweep so the triangulation can be built and tested on real data.")
            .font(.caption)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
        HStack {
            Button("Again") { model.retake() }
                .buttonStyle(.bordered)
            if let url = model.sweepExportURL {
                ShareLink(item: url,
                          preview: SharePreview("Grip sweep", image: Image(systemName: "rotate.3d"))) {
                    Label("Export sweep", systemImage: "square.and.arrow.up")
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }

    @ViewBuilder
    private var liveGuidance: some View {
        if model.hand == nil {
            Text("Show the hand holding the pen, from the side.")
                .font(.footnote)
                .multilineTextAlignment(.center)
        } else if model.isReadyToCapture {
            Text("All fingertips visible. Hold still and capture.")
                .font(.footnote.weight(.medium))
                .foregroundStyle(.green)
                .multilineTextAlignment(.center)
        } else {
            Text("Can't clearly see: \(model.missingDescription).\nTry turning the hand or the phone.")
                .font(.footnote)
                .foregroundStyle(.orange)
                .multilineTextAlignment(.center)
        }
    }

    // Mac address field + Send button + result of the upload
    private var sendToMacControls: some View {
        VStack(spacing: 8) {
            HStack {
                TextField("Mac address, e.g. 192.168.1.23:8000", text: $model.serverAddress)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .textFieldStyle(.roundedBorder)
                Button {
                    model.sendToMac()
                } label: {
                    Label("Send", systemImage: "paperplane")
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.serverAddress.isEmpty || model.uploadState == .sending)
            }
            switch model.uploadState {
            case .idle:
                EmptyView()
            case .sending:
                ProgressView("Building grip on Mac…")
                    .font(.footnote)
            case .done(let summary):
                Text(summary)
                    .font(.footnote)
                    .foregroundStyle(.green)
                    .multilineTextAlignment(.center)
            case .failed(let message):
                Text(message)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .multilineTextAlignment(.center)
            }
        }
    }

    private func resultRow(_ m: FingerMeasurement) -> some View {
        let isMeasured = m.source == .measured
        return VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(m.finger)
                    .fontWeight(.semibold)
                    .frame(width: 64, alignment: .leading)
                Text("\(m.heightMM, specifier: "%.0f") mm up")
                Spacer()
                Text("tilt \(m.tiltDeg, specifier: "%.0f")°")
                Text(isMeasured ? "measured" : "estimated")
                    .font(.caption2.weight(.semibold))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background((isMeasured ? Color.green : Color.orange).opacity(0.25), in: Capsule())
            }
            .monospacedDigit()
            ForEach(m.notes, id: \.self) { note in
                Text(note)
                    .font(.caption)
                    .foregroundStyle(.orange)
            }
        }
    }
}

// No #Preview: the camera only works on a real iPhone, not in Xcode's preview canvas.
