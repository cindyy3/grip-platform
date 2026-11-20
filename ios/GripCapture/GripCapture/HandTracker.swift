//
//  HandTracker.swift
//  GripCapture
//
//  Runs Apple's Vision hand-pose detection on camera frames in the background,
//  about 15 times a second, so the live video stays smooth.
//

import CoreGraphics
import CoreVideo
import Foundation
import Vision

final class HandTracker {
    /// Called on the main thread with each new result (nil = no hand found).
    var onResult: ((HandPose?) -> Void)?

    private let queue = DispatchQueue(label: "hand-tracking", qos: .userInitiated)
    private var isBusy = false
    private var lastRun: TimeInterval = 0
    private let interval: TimeInterval = 1.0 / 15.0   // ~15 detections per second

    /// Hand a camera frame to the tracker. Frames are skipped while the previous
    /// one is still being processed, or if it's too soon since the last run.
    func process(pixelBuffer: CVPixelBuffer,
                 timestamp: TimeInterval,
                 displayTransform: CGAffineTransform,
                 viewSize: CGSize,
                 camera: CameraSnapshot) {
        guard !isBusy, timestamp - lastRun >= interval else { return }
        isBusy = true
        lastRun = timestamp

        nonisolated(unsafe) let buffer = pixelBuffer
        queue.async { [weak self] in
            let pose = HandTracker.detect(in: buffer,
                                          displayTransform: displayTransform,
                                          viewSize: viewSize,
                                          camera: camera)
            Task { @MainActor in
                guard let self else { return }
                self.isBusy = false
                self.onResult?(pose)
            }
        }
    }

    /// Runs on the background queue.
    nonisolated static func detect(in buffer: CVPixelBuffer,
                                   displayTransform: CGAffineTransform,
                                   viewSize: CGSize,
                                   camera: CameraSnapshot) -> HandPose? {
        let request = VNDetectHumanHandPoseRequest()
        request.maximumHandCount = 1

        // The camera sensor delivers landscape images; `.right` tells Vision the
        // phone is held upright (portrait), so it sees the hand the right way up.
        let handler = VNImageRequestHandler(cvPixelBuffer: buffer, orientation: .right)
        do {
            try handler.perform([request])
        } catch {
            return nil
        }
        guard let observation = request.results?.first,
              let points = try? observation.recognizedPoints(.all) else {
            return nil
        }

        var joints: [Joint: HandPoint] = [:]
        for joint in Joint.allCases {
            guard let p = points[joint.visionName], p.confidence >= HandPose.minConfidence else {
                continue
            }
            // Coordinate conversion, in two steps:
            // 1. Vision gives a 0...1 point in the upright (portrait) image, with the
            //    origin at the BOTTOM-left. Convert to the raw landscape camera image,
            //    origin TOP-left (undoing the `.right` rotation).
            let raw = CGPoint(x: 1 - p.location.y, y: 1 - p.location.x)
            // 2. ARKit's displayTransform maps the raw image to the screen, including
            //    the cropping the camera view does to fill the screen.
            let onScreen = raw.applying(displayTransform)
            joints[joint] = HandPoint(
                location: CGPoint(x: onScreen.x * viewSize.width,
                                  y: onScreen.y * viewSize.height),
                confidence: p.confidence,
                imagePoint: CGPoint(x: raw.x * camera.imageSize.width,
                                    y: raw.y * camera.imageSize.height)
            )
        }
        return joints.isEmpty ? nil : HandPose(joints: joints, camera: camera)
    }
}
