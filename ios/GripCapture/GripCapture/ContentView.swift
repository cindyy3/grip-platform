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

            // 3D sweep: show the saved first/last frame full-screen for marking the pen.
            // Its size is passed to the model to convert taps into camera-image pixels.
            if model.phase == .sweepMarking, let snapshot = model.currentMarkSnapshot {
                GeometryReader { geo in
                    Image(uiImage: snapshot.image)
                        .resizable()
                        .scaledToFill()
                        .frame(width: geo.size.width, height: geo.size.height)
                        .clipped()
                        .onAppear { model.sweepViewSize = geo.size }
                        .onChange(of: geo.size) { _, size in model.sweepViewSize = size }
                }
                .ignoresSafeArea()
            }

            // While frozen, show the steadied capture instead of the live points.
            // This view also handles placing the pen ends (same coordinates as the drawing).
            HandOverlay(hand: overlayHand,
                        penTip: overlayPenTip,
                        penEnd: overlayPenEnd,
                        isPlacing: model.phase == .markingPen || model.phase == .sweepMarking,
                        onPlace: { point in
                            if model.phase == .sweepMarking {
                                model.placeSweepPen(at: point)
                            } else {
                                model.tap(at: point)
                            }
                        })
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

    // What the overlay draws for the current step
    private var overlayHand: HandPose? {
        switch model.phase {
        case .sweepMarking, .sweepDone: return nil
        default: return model.isFrozen ? model.captured?.pose : model.hand
        }
    }

    private var overlayPenTip: CGPoint? {
        model.phase == .sweepMarking ? model.sweepPenTips[model.sweepMarkIndex] : model.penTip
    }

    private var overlayPenEnd: CGPoint? {
        model.phase == .sweepMarking ? model.sweepPenEnds[model.sweepMarkIndex] : model.penEnd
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

            case .sweepFinishing:
                ProgressView("Saving the last frame…")

            case .sweepMarking:
                sweepMarkingControls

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
    private var sweepMarkingControls: some View {
        Text(model.sweepMarkInstruction)
            .font(.callout.weight(.medium))
            .multilineTextAlignment(.center)
        if model.sweepMarkIndex == 1 && model.sweepMarkComplete {
            HStack {
                Text("Pen length")
                TextField("mm", text: $model.sweepPenLengthText)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 80)
                Text("mm")
            }
        }
        HStack {
            Button("Cancel") { model.retake() }
                .buttonStyle(.bordered)
            Button(model.sweepMarkIndex == 0 ? "Next frame" : "Continue") { model.nextSweepMark() }
                .buttonStyle(.borderedProminent)
                .disabled(!model.sweepMarkComplete)
        }
    }

    @ViewBuilder
    private var sweepDoneControls: some View {
        Text("Recorded \(model.sweepFrames.count) frames covering \(Int(model.sweepCoverage.degrees.rounded()))°, about \(model.sweepAveragePoints, specifier: "%.0f") confident hand points per frame. Pen marked on both frames.")
            .font(.footnote)
            .multilineTextAlignment(.center)
        sendControls { model.sendSweepToMac() }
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

    private var sendToMacControls: some View {
        sendControls { model.sendToMac() }
    }

    // Mac address field + Send button + result of the upload (shared by quick capture and sweep)
    private func sendControls(action: @escaping () -> Void) -> some View {
        VStack(spacing: 8) {
            HStack {
                TextField("Mac address, e.g. 192.168.1.23:8000", text: $model.serverAddress)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .textFieldStyle(.roundedBorder)
                Button {
                    action()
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
