//
//  CameraView.swift
//  GripCapture
//
//  Live camera feed using ARKit (through RealityKit's ARView).
//

import SwiftUI
import ARKit
import RealityKit

struct CameraView: UIViewRepresentable {
    let model: CaptureModel

    func makeCoordinator() -> Coordinator {
        Coordinator(model: model)
    }

    func makeUIView(context: Context) -> ARView {
        let arView = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
        arView.session.delegate = context.coordinator

        let config = ARWorldTrackingConfiguration()
        arView.session.run(config)
        return arView
    }

    func updateUIView(_ uiView: ARView, context: Context) {}

    static func dismantleUIView(_ uiView: ARView, coordinator: Coordinator) {
        uiView.session.pause()
    }

    // Receives callbacks from ARKit. ARKit calls these on the main thread,
    // so it's safe to update the model inside MainActor.assumeIsolated.
    final class Coordinator: NSObject, ARSessionDelegate {
        let model: CaptureModel
        private var frameCount = 0
        private var windowStart: TimeInterval = 0

        init(model: CaptureModel) {
            self.model = model
        }

        // Called every camera frame (~60 times a second).
        // Only read what we need (the timestamp). Holding on to ARFrame objects
        // makes ARKit stop delivering new frames.
        nonisolated func session(_ session: ARSession, didUpdate frame: ARFrame) {
            let t = frame.timestamp
            MainActor.assumeIsolated {
                self.countFrame(at: t)
            }
        }

        // Called when ARKit's tracking quality changes.
        nonisolated func session(_ session: ARSession, cameraDidChangeTrackingState camera: ARCamera) {
            let (text, good) = Self.describe(camera.trackingState)
            MainActor.assumeIsolated {
                self.model.trackingStatus = text
                self.model.isTrackingGood = good
            }
        }

        private func countFrame(at t: TimeInterval) {
            if windowStart == 0 { windowStart = t }
            frameCount += 1
            let elapsed = t - windowStart
            if elapsed >= 1 {
                model.framesPerSecond = Int((Double(frameCount) / elapsed).rounded())
                frameCount = 0
                windowStart = t
            }
        }

        nonisolated static func describe(_ state: ARCamera.TrackingState) -> (String, Bool) {
            switch state {
            case .normal:
                return ("Tracking", true)
            case .notAvailable:
                return ("Tracking not available", false)
            case .limited(let reason):
                switch reason {
                case .initializing:
                    return ("Starting up: move the phone slowly", false)
                case .excessiveMotion:
                    return ("Moving too fast", false)
                case .insufficientFeatures:
                    return ("Not enough detail: add light", false)
                case .relocalizing:
                    return ("Relocalizing", false)
                @unknown default:
                    return ("Limited tracking", false)
                }
            }
        }
    }
}
