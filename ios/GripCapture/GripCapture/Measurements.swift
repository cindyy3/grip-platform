//
//  Measurements.swift
//  GripCapture
//
//  Turns a captured hand + the two pen taps into numbers the grip generator
//  can use: how far up the pen each finger sits, and how tilted it is.
//
//  Everything here is 2D (what the camera sees). The pen is the ruler: the
//  therapist enters its real length, so screen distance along it -> mm.
//
//  Occlusion handling (fingers hidden behind the pen):
//  1. A point must be seen in at least half the recorded frames.
//  2. A point that jumps around while the hand is still is probably a guess
//     (Vision guesses hidden points), so it isn't trusted.
//  3. Finger proportions must be plausible.
//  Anything that fails falls back to a default value labeled "estimated".
//

import CoreGraphics
import Foundation

// MARK: - Steadying a 2-second recording

/// How reliable one joint was across the recording.
nonisolated struct JointStats: Sendable {
    /// Fraction of recorded frames where the joint was detected (0...1).
    let seenFraction: Double
    /// How much it moved around its median position, in screen points (RMS).
    let spread: CGFloat
}

/// The result of a recording: one steadied pose plus how reliable each joint was.
nonisolated struct SteadyHand: Sendable {
    let pose: HandPose
    let stats: [Joint: JointStats]
    let frameCount: Int
}

extension HandPose {
    /// Combine many frames into one steadier pose.
    ///
    /// 1. Remove drift: a handheld phone (or a not-quite-still hand) makes the
    ///    whole hand slide a few mm over 2 seconds. Each frame is shifted to line
    ///    up with the last good frame, which is also the frozen frame the pen is
    ///    tapped on, so the hand and the pen taps match.
    /// 2. For each joint, take the median position across the frames where it
    ///    was seen, and record how often it was seen and how much it still
    ///    moved after drift removal. Real points barely move; guessed hidden
    ///    points keep jittering.
    nonisolated static func steady(_ samples: [HandPose],
                                   totalFrames: Int,
                                   minSeenFraction: Double = 0.5) -> SteadyHand? {
        guard totalFrames > 0,
              let reference = samples.last(where: { $0.goodPointCount >= 6 }) ?? samples.last
        else { return nil }
        let aligned = samples.compactMap { align($0, to: reference) }

        var joints: [Joint: HandPoint] = [:]
        var stats: [Joint: JointStats] = [:]

        for joint in Joint.allCases {
            let points = aligned.compactMap { $0.joints[joint] }
            let seen = Double(points.count) / Double(totalFrames)
            guard seen >= minSeenFraction, points.count >= 3 else { continue }

            let xs = points.map { $0.location.x }.sorted()
            let ys = points.map { $0.location.y }.sorted()
            let median = CGPoint(x: xs[xs.count / 2], y: ys[ys.count / 2])

            let squared = points.map { p -> CGFloat in
                let dx = p.location.x - median.x
                let dy = p.location.y - median.y
                return dx * dx + dy * dy
            }
            let spread = (squared.reduce(0, +) / CGFloat(points.count)).squareRoot()
            let meanConfidence = points.map { $0.confidence }.reduce(0, +) / Float(points.count)

            joints[joint] = HandPoint(location: median, confidence: meanConfidence)
            stats[joint] = JointStats(seenFraction: seen, spread: spread)
        }
        guard !joints.isEmpty else { return nil }
        return SteadyHand(pose: HandPose(joints: joints), stats: stats, frameCount: totalFrames)
    }

    /// Shift a frame so its hand lines up with the reference frame (undoes drift
    /// of the whole hand or phone). The shift is the median offset of confident
    /// points both frames share, so one jumping point doesn't throw it off.
    /// Returns nil if the frames share too few confident points to line up.
    nonisolated static func align(_ frame: HandPose, to reference: HandPose,
                                  minShared: Int = 4) -> HandPose? {
        var dxs: [CGFloat] = []
        var dys: [CGFloat] = []
        for (joint, p) in frame.joints where p.confidence >= goodConfidence {
            guard let r = reference.joints[joint], r.confidence >= goodConfidence else { continue }
            dxs.append(p.location.x - r.location.x)
            dys.append(p.location.y - r.location.y)
        }
        guard dxs.count >= minShared else { return nil }
        let dx = dxs.sorted()[dxs.count / 2]
        let dy = dys.sorted()[dys.count / 2]

        var shifted: [Joint: HandPoint] = [:]
        for (joint, p) in frame.joints {
            shifted[joint] = HandPoint(location: CGPoint(x: p.location.x - dx, y: p.location.y - dy),
                                       confidence: p.confidence,
                                       imagePoint: p.imagePoint)
        }
        return HandPose(joints: shifted, camera: frame.camera)
    }
}

// MARK: - Finger measurements

nonisolated struct FingerMeasurement: Identifiable, Sendable {
    enum Source: Sendable {
        case measured    // from the camera
        case estimated   // default value, because the finger couldn't be measured reliably
    }

    let finger: String
    /// Distance along the pen from the writing tip to the finger pad, mm.
    let heightMM: Double
    /// Angle between the finger and the pen as seen by the camera.
    /// 0 = finger lies along the pen, 90 = straight across it.
    let tiltDeg: Double
    let source: Source
    /// Why it was estimated, or warnings about a measured value.
    let notes: [String]

    var id: String { finger }
}

nonisolated enum Measurements {
    /// For each gripping finger: the knuckle nearest the tip, the tip, and the
    /// default values used when it can't be measured. Defaults match the grip
    /// generator's placeholder values (generator/grip_generator.py).
    static let fingers: [(name: String, base: Joint, tip: Joint,
                          defaultHeightMM: Double, defaultTiltDeg: Double)] = [
        ("Thumb", .thumbIP, .thumbTip, 15, 45),
        ("Index", .indexDIP, .indexTip, 17, 20),
        ("Middle", .middleDIP, .middleTip, 12, 70),
    ]

    /// The 6 points that must be visible to measure all three fingers.
    static let keyJoints: [Joint] = fingers.flatMap { [$0.base, $0.tip] }

    /// Plain-English names for the key points (for on-screen hints).
    static func label(_ joint: Joint) -> String {
        switch joint {
        case .thumbIP: return "thumb knuckle"
        case .thumbTip: return "thumb tip"
        case .indexDIP: return "index knuckle"
        case .indexTip: return "index tip"
        case .middleDIP: return "middle knuckle"
        case .middleTip: return "middle tip"
        default: return joint.rawValue
        }
    }

    /// Vision's "tip" point is the very end of the finger. The pad that presses
    /// on the pen sits a bit back from that, so estimate it 65% of the way
    /// from the last knuckle to the tip. (A guess; worth checking on real hands.)
    static let padFraction: CGFloat = 0.65

    /// A real point on a still hand barely moves. More than this = probably a guess. (Placeholder.)
    static let maxSpreadMM: Double = 3.0
    /// Plausible length of the last finger segment as the camera sees it.
    /// Lower bound is low because a finger pointing toward the camera looks shorter.
    static let segmentRangeMM: ClosedRange<Double> = 8...35
    /// A finger pad farther than this from the pen line probably isn't on the pen.
    static let maxOffAxisMM: Double = 15

    static func compute(steady: SteadyHand,
                        penTip: CGPoint,
                        penEnd: CGPoint,
                        penLengthMM: Double) -> [FingerMeasurement] {
        let axis = CGVector(dx: penEnd.x - penTip.x, dy: penEnd.y - penTip.y)
        let axisLength = hypot(axis.dx, axis.dy)
        guard axisLength > 1 else { return [] }
        let u = CGVector(dx: axis.dx / axisLength, dy: axis.dy / axisLength)   // unit vector along the pen
        let mmPerPoint = penLengthMM / Double(axisLength)

        var results: [FingerMeasurement] = []
        for f in fingers {
            func estimated(_ reason: String) -> FingerMeasurement {
                FingerMeasurement(finger: f.name, heightMM: f.defaultHeightMM,
                                  tiltDeg: f.defaultTiltDeg, source: .estimated, notes: [reason])
            }

            // 1. Seen in enough frames?
            guard let base = steady.pose.joints[f.base], let tip = steady.pose.joints[f.tip] else {
                results.append(estimated("Not seen in enough frames (probably hidden)"))
                continue
            }

            // 2. Steady while the hand was still?
            let spreadPoints = max(steady.stats[f.base]?.spread ?? 0, steady.stats[f.tip]?.spread ?? 0)
            let spreadMM = Double(spreadPoints) * mmPerPoint
            if spreadMM > maxSpreadMM {
                results.append(estimated(String(format: "Point moved %.1f mm while still (probably a guess)", spreadMM)))
                continue
            }

            // 3. Plausible finger proportions?
            let dir = CGVector(dx: tip.location.x - base.location.x, dy: tip.location.y - base.location.y)
            let dirLength = hypot(dir.dx, dir.dy)
            let segmentMM = Double(dirLength) * mmPerPoint
            if !segmentRangeMM.contains(segmentMM) {
                results.append(estimated(String(format: "Finger segment came out %.0f mm (expected %.0f–%.0f)",
                                                segmentMM, segmentRangeMM.lowerBound, segmentRangeMM.upperBound)))
                continue
            }

            // Passed: measure it.
            let pad = CGPoint(
                x: base.location.x + padFraction * dir.dx,
                y: base.location.y + padFraction * dir.dy
            )
            // Position of the pad relative to the pen tip, split into
            // "along the pen" and "sideways from the pen line"
            let rel = CGVector(dx: pad.x - penTip.x, dy: pad.y - penTip.y)
            let along = rel.dx * u.dx + rel.dy * u.dy
            let across = abs(rel.dx * u.dy - rel.dy * u.dx)

            let cosAngle = abs((dir.dx * u.dx + dir.dy * u.dy) / dirLength)
            let tilt = acos(min(1, cosAngle)) * 180 / .pi

            // 4. Is the pad actually on the pen? A thumb wrapped in front of the pen
            //    can look like it's touching from the side, but its pad is off the line.
            let offAxisMM = Double(across) * mmPerPoint
            if offAxisMM > maxOffAxisMM {
                results.append(estimated(String(format: "Pad is %.0f mm from the pen line (probably not touching the pen here, or redo the pen taps)", offAxisMM)))
                continue
            }

            results.append(FingerMeasurement(
                finger: f.name,
                heightMM: Double(along) * mmPerPoint,
                tiltDeg: Double(tilt),
                source: .measured,
                notes: []
            ))
        }
        return results
    }
}
