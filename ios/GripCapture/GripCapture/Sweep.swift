//
//  Sweep.swift
//  GripCapture
//
//  The 3D sweep, step 1: recording. While the hand holds still, the phone arcs
//  around it. For every frame we keep the hand points AND where the camera was,
//  so later (step 2) the points can be triangulated into 3D.
//
//  ARKit conventions, saved in the export so the math side knows them:
//  - cameraTransform: camera-to-world, 4x4, column-major, meters. In camera
//    space +X is right and +Y is up in the raw (landscape) image, and the camera
//    looks down -Z.
//  - intrinsics: 3x3, column-major, pixels of the raw image:
//    [fx, 0, 0,  0, fy, 0,  cx, cy, 1].
//  - joint x, y: pixels in the raw landscape camera image, origin top-left.
//

import CoreGraphics
import Foundation
import simd
import UIKit

/// Where the camera was and how it sees, for one frame.
nonisolated struct CameraSnapshot: Sendable {
    let timestamp: TimeInterval
    /// Camera-to-world transform, 16 floats, column-major (meters).
    let transform: [Float]
    /// Camera intrinsics, 9 floats, column-major (pixels).
    let intrinsics: [Float]
    /// Size of the raw camera image in pixels (landscape).
    let imageSize: CGSize

    init(timestamp: TimeInterval, transform m: simd_float4x4, intrinsics k: simd_float3x3, imageSize: CGSize) {
        self.timestamp = timestamp
        self.transform = [m.columns.0, m.columns.1, m.columns.2, m.columns.3].flatMap { [$0.x, $0.y, $0.z, $0.w] }
        self.intrinsics = [k.columns.0, k.columns.1, k.columns.2].flatMap { [$0.x, $0.y, $0.z] }
        self.imageSize = imageSize
    }

    /// Camera position in the world (meters).
    var position: SIMD3<Float> { SIMD3(transform[12], transform[13], transform[14]) }
    /// Direction the camera looks (its -Z axis).
    var forward: SIMD3<Float> { -SIMD3(transform[8], transform[9], transform[10]) }
}

/// Tracks how far around the hand the phone has moved, live.
///
/// We don't know where the hand is in 3D yet (that's step 2), so assume it's
/// ~35 cm in front of the first camera position, and measure the angle between
/// the lines from that point to each camera position. Moving in an arc around
/// the hand increases it; just turning the phone in place barely does (which is
/// good: turning in place gives no depth information).
nonisolated struct SweepCoverage: Sendable {
    static let assumedHandDistance: Float = 0.35

    private var anchor: SIMD3<Float>?
    private var directions: [SIMD3<Float>] = []
    private(set) var degrees: Double = 0

    mutating func add(_ camera: CameraSnapshot) {
        if anchor == nil {
            anchor = camera.position + camera.forward * Self.assumedHandDistance
        }
        guard let anchor else { return }
        let offset = camera.position - anchor
        guard simd_length(offset) > 0.01 else { return }
        let dir = simd_normalize(offset)
        for d in directions {
            let angle = acos(min(1, max(-1, simd_dot(d, dir)))) * 180 / .pi
            degrees = max(degrees, Double(angle))
        }
        directions.append(dir)
    }
}

// MARK: - Pen marking (step 3)

/// A frozen frame, shown full-screen so the therapist can mark the pen ends on it.
/// Two are taken per sweep: one when it starts, one when it ends (opposite sides of the arc).
struct SweepSnapshot {
    let image: UIImage          // upright (portrait)
    let camera: CameraSnapshot
}

nonisolated enum SweepGeometry {
    /// Convert a point on screen to a pixel in the raw (landscape) camera image,
    /// for a snapshot shown full-screen with "fill" scaling (like the live camera).
    ///
    /// The upright image is the raw image turned 90 degrees clockwise, so it's
    /// imageSize.height wide and imageSize.width tall. "Fill" scales it up until
    /// it covers the screen and centers it, cropping the overflow.
    static func rawPixel(fromScreen p: CGPoint, viewSize: CGSize, imageSize: CGSize) -> CGPoint {
        let w = imageSize.height, h = imageSize.width          // upright image size
        let scale = max(viewSize.width / w, viewSize.height / h)
        let offsetX = (viewSize.width - w * scale) / 2
        let offsetY = (viewSize.height - h * scale) / 2
        let u = (p.x - offsetX) / scale / w                    // 0...1 across the upright image
        let v = (p.y - offsetY) / scale / h                    // 0...1 down the upright image
        // upright -> raw landscape (undo the clockwise turn), same as the hand tracker
        return CGPoint(x: v * imageSize.width, y: (1 - u) * imageSize.height)
    }
}

// MARK: - Export of the sweep (what the backend's POST /sweeps reads)

nonisolated struct SweepFile: Codable, Sendable {
    var schema = "grip-sweep/v1"
    var createdAt: String
    var app = "GripCapture"
    var conventions = "cameraTransform: camera-to-world 4x4 column-major meters, camera looks down -Z, "
        + "+X right / +Y up in the raw landscape image. intrinsics: 3x3 column-major pixels. "
        + "joint x,y: pixels in the raw landscape image, origin top-left."
    var coverageDeg: Double
    var frames: [Frame]
    var pen: PenInfo?

    struct PenInfo: Codable, Sendable {
        var lengthMM: Double?
        var taps: [PenTap]
    }

    /// The pen ends tapped on one snapshot, with that snapshot's camera.
    struct PenTap: Codable, Sendable {
        var t: Double
        var cameraTransform: [Float]
        var intrinsics: [Float]
        var tip: [Double]   // raw image pixels [x, y]
        var end: [Double]
    }

    struct Frame: Codable, Sendable {
        var t: Double
        var cameraTransform: [Float]
        var intrinsics: [Float]
        var imageWidth: Double
        var imageHeight: Double
        var joints: [JointObs]
    }

    struct JointObs: Codable, Sendable {
        var name: String
        var x: Double
        var y: Double
        var confidence: Double
    }

    init(frames poses: [HandPose], coverageDeg: Double, pen: PenInfo? = nil, date: Date = Date()) {
        createdAt = ISO8601DateFormatter().string(from: date)
        self.pen = pen
        self.coverageDeg = (coverageDeg * 10).rounded() / 10
        frames = poses.compactMap { pose in
            guard let cam = pose.camera else { return nil }
            let joints = Joint.allCases.compactMap { joint -> JointObs? in
                guard let p = pose.joints[joint] else { return nil }
                return JointObs(name: joint.rawValue,
                                x: (Double(p.imagePoint.x) * 10).rounded() / 10,
                                y: (Double(p.imagePoint.y) * 10).rounded() / 10,
                                confidence: (Double(p.confidence) * 1000).rounded() / 1000)
            }
            return Frame(t: cam.timestamp, cameraTransform: cam.transform, intrinsics: cam.intrinsics,
                         imageWidth: Double(cam.imageSize.width), imageHeight: Double(cam.imageSize.height),
                         joints: joints)
        }
    }

    func write() throws -> URL {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(self)
        let stamp = createdAt.replacingOccurrences(of: ":", with: "-")
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("grip-sweep-\(stamp).json")
        try data.write(to: url)
        return url
    }
}
