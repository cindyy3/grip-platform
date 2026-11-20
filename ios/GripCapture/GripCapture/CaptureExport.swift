//
//  CaptureExport.swift
//  GripCapture
//
//  Saves a capture as a JSON file that the Python side reads
//  (generator/capture_to_grip.py). The format is versioned with "schema" so
//  the converter can reject files it doesn't understand.
//
//  Joint positions are saved relative to the pen, in mm, not as screen pixels:
//    alongMM  = distance along the pen from the writing tip
//    acrossMM = sideways distance from the pen line (sign = which side)
//  That way the file doesn't depend on the phone's screen size.
//

import CoreGraphics
import Foundation

nonisolated struct CaptureFile: Codable, Sendable {
    var schema = "grip-capture/v1"
    var createdAt: String
    var app = "GripCapture"
    var object: ObjectInfo
    var frameCount: Int
    var fingers: [FingerEntry]
    var joints: [JointEntry]

    struct ObjectInfo: Codable, Sendable {
        var type: String
        var lengthMM: Double
    }

    struct FingerEntry: Codable, Sendable {
        var finger: String
        var heightMM: Double
        var tiltDeg: Double
        var source: String      // "measured" or "estimated"
        var notes: [String]
    }

    struct JointEntry: Codable, Sendable {
        var name: String
        var alongMM: Double
        var acrossMM: Double
        var confidence: Double
        var seenFraction: Double
        var spreadMM: Double
    }
}

nonisolated enum CaptureExport {
    /// Round to 0.1 so the file is readable (sub-0.1 mm precision is noise here anyway).
    private static func r1(_ x: Double) -> Double { (x * 10).rounded() / 10 }

    static func make(steady: SteadyHand,
                     penTip: CGPoint,
                     penEnd: CGPoint,
                     penLengthMM: Double,
                     measurements: [FingerMeasurement],
                     date: Date = Date()) -> CaptureFile? {
        let axis = CGVector(dx: penEnd.x - penTip.x, dy: penEnd.y - penTip.y)
        let axisLength = hypot(axis.dx, axis.dy)
        guard axisLength > 1 else { return nil }
        let u = CGVector(dx: axis.dx / axisLength, dy: axis.dy / axisLength)
        let mmPerPoint = penLengthMM / Double(axisLength)

        let joints: [CaptureFile.JointEntry] = Joint.allCases.compactMap { joint in
            guard let p = steady.pose.joints[joint] else { return nil }
            let rel = CGVector(dx: p.location.x - penTip.x, dy: p.location.y - penTip.y)
            let along = Double(rel.dx * u.dx + rel.dy * u.dy) * mmPerPoint
            let across = Double(rel.dx * u.dy - rel.dy * u.dx) * mmPerPoint
            let stats = steady.stats[joint]
            return CaptureFile.JointEntry(
                name: joint.rawValue,
                alongMM: r1(along),
                acrossMM: r1(across),
                confidence: r1(Double(p.confidence) * 100) / 100,
                seenFraction: r1((stats?.seenFraction ?? 0) * 100) / 100,
                spreadMM: r1(Double(stats?.spread ?? 0) * mmPerPoint)
            )
        }

        let fingers = measurements.map { m in
            CaptureFile.FingerEntry(
                finger: m.finger,
                heightMM: r1(m.heightMM),
                tiltDeg: r1(m.tiltDeg),
                source: m.source == .measured ? "measured" : "estimated",
                notes: m.notes
            )
        }

        return CaptureFile(
            createdAt: ISO8601DateFormatter().string(from: date),
            object: .init(type: "pen", lengthMM: penLengthMM),
            frameCount: steady.frameCount,
            fingers: fingers,
            joints: joints
        )
    }

    /// Writes the file to the app's temporary folder and returns its URL (for the share sheet).
    static func write(_ file: CaptureFile) throws -> URL {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let data = try encoder.encode(file)
        let stamp = file.createdAt.replacingOccurrences(of: ":", with: "-")
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("grip-capture-\(stamp).json")
        try data.write(to: url)
        return url
    }
}
