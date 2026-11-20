//
//  CameraView.swift
//  GripCapture
//
//  Live camera feed using ARKit (through RealityKit's ARView).
//  ARKit also tracks where the phone is in space every frame. We don't use that
//  yet, but milestone 6 (the 3D sweep) depends on it.
//  Each frame is also handed to HandTracker to find the hand.
//

import SwiftUI
import ARKit
import CoreImage
import RealityKit
import UIKit

struct CameraView: UIViewRepresentable {
    let model: CaptureModel
    /// When true, the camera pauses and the screen keeps showing the last frame.
    var isFrozen: Bool = false

    func makeCoordinator() -> Coordinator {
        Coordinator(model: model)
    }

    func makeUIView(context: Context) -> ARView {
        let arView = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
        arView.session.delegate = context.coordinator
        context.coordinator.arView = arView
        arView.session.run(context.coordinator.config)
        return arView
    }

    func updateUIView(_ uiView: ARView, context: Context) {
        context.coordinator.setFrozen(isFrozen, view: uiView)
    }

    static func dismantleUIView(_ uiView: ARView, coordinator: Coordinator) {
        uiView.session.pause()
    }

    // Receives callbacks from ARKit. ARKit calls these on the main thread,
    // so it's safe to update the model inside MainActor.assumeIsolated.
    final class Coordinator: NSObject, ARSessionDelegate {
        let model: CaptureModel
        weak var arView: ARView?
        let config = ARWorldTrackingConfiguration()
        private let handTracker = HandTracker()
        private let ciContext = CIContext()
        private var frameCount = 0
        private var windowStart: TimeInterval = 0
        private var isFrozen = false

        init(model: CaptureModel) {
            self.model = model
            super.init()
            handTracker.onResult = { [weak self] pose in
                self?.model.receive(pose)
            }
        }

        /// Pausing an ARKit session leaves the last frame on screen, which is
        /// exactly the "frozen" view we want for tapping the pen ends.
        func setFrozen(_ frozen: Bool, view: ARView) {
            guard frozen != isFrozen else { return }
            isFrozen = frozen
            if frozen {
                view.session.pause()
            } else {
                view.session.run(config)
            }
        }

        // Called every camera frame (~60 times a second).
        // Don't store the ARFrame anywhere: holding on to frames makes ARKit
        // stop delivering new ones. We only pass the image on, and the tracker
        // processes one at a time.
        nonisolated func session(_ session: ARSession, didUpdate frame: ARFrame) {
            let t = frame.timestamp
            nonisolated(unsafe) let currentFrame = frame
            MainActor.assumeIsolated {
                self.countFrame(at: t)
                guard let view = self.arView, view.bounds.size != .zero else { return }
                let size = view.bounds.size
                let transform = currentFrame.displayTransform(for: .portrait, viewportSize: size)
                let camera = CameraSnapshot(timestamp: t,
                                            transform: currentFrame.camera.transform,
                                            intrinsics: currentFrame.camera.intrinsics,
                                            imageSize: currentFrame.camera.imageResolution)
                // The sweep asks for a still image of this frame (at its start and end)
                if self.model.wantsSnapshot {
                    self.model.wantsSnapshot = false
                    if let image = self.makeImage(currentFrame.capturedImage) {
                        self.model.receiveSnapshot(SweepSnapshot(image: image, camera: camera))
                    }
                }
                self.handTracker.process(pixelBuffer: currentFrame.capturedImage,
                                         timestamp: t,
                                         displayTransform: transform,
                                         viewSize: size,
                                         camera: camera)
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

        /// Copy a camera frame into an upright UIImage (only done twice per sweep).
        private func makeImage(_ buffer: CVPixelBuffer) -> UIImage? {
            let ci = CIImage(cvPixelBuffer: buffer)
            guard let cg = ciContext.createCGImage(ci, from: ci.extent) else { return nil }
            return UIImage(cgImage: cg, scale: 1, orientation: .right)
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
