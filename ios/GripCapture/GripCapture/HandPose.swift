//
//  HandPose.swift
//  GripCapture
//
//  The 21 hand points Apple's Vision framework detects, in our own types
//  (plain Swift, so they're easy to pass between threads and save as JSON later).
//

import CoreGraphics
import Vision

/// The 21 points Vision tracks on a hand.
/// MCP = base knuckle, PIP = middle knuckle, DIP = knuckle nearest the tip.
/// Thumb: CMC = base near the wrist, MP = middle, IP = knuckle nearest the tip.
nonisolated enum Joint: String, CaseIterable, Sendable {
    case wrist
    case thumbCMC, thumbMP, thumbIP, thumbTip
    case indexMCP, indexPIP, indexDIP, indexTip
    case middleMCP, middlePIP, middleDIP, middleTip
    case ringMCP, ringPIP, ringDIP, ringTip
    case littleMCP, littlePIP, littleDIP, littleTip

    /// Each finger as a chain from the wrist out to the tip (used to draw the skeleton).
    static let fingers: [[Joint]] = [
        [.wrist, .thumbCMC, .thumbMP, .thumbIP, .thumbTip],
        [.wrist, .indexMCP, .indexPIP, .indexDIP, .indexTip],
        [.wrist, .middleMCP, .middlePIP, .middleDIP, .middleTip],
        [.wrist, .ringMCP, .ringPIP, .ringDIP, .ringTip],
        [.wrist, .littleMCP, .littlePIP, .littleDIP, .littleTip],
    ]

    var isTip: Bool {
        self == .thumbTip || self == .indexTip || self == .middleTip
            || self == .ringTip || self == .littleTip
    }

    /// Vision's name for this joint.
    var visionName: VNHumanHandPoseObservation.JointName {
        switch self {
        case .wrist: return .wrist
        case .thumbCMC: return .thumbCMC
        case .thumbMP: return .thumbMP
        case .thumbIP: return .thumbIP
        case .thumbTip: return .thumbTip
        case .indexMCP: return .indexMCP
        case .indexPIP: return .indexPIP
        case .indexDIP: return .indexDIP
        case .indexTip: return .indexTip
        case .middleMCP: return .middleMCP
        case .middlePIP: return .middlePIP
        case .middleDIP: return .middleDIP
        case .middleTip: return .middleTip
        case .ringMCP: return .ringMCP
        case .ringPIP: return .ringPIP
        case .ringDIP: return .ringDIP
        case .ringTip: return .ringTip
        case .littleMCP: return .littleMCP
        case .littlePIP: return .littlePIP
        case .littleDIP: return .littleDIP
        case .littleTip: return .littleTip
        }
    }
}

/// One detected point, already converted to screen coordinates.
nonisolated struct HandPoint: Sendable {
    var location: CGPoint      // in points, same coordinate space as the camera view
    var confidence: Float      // 0...1 from Vision
    /// Same point in the raw camera image, in pixels (landscape, origin top-left).
    /// Used for 3D triangulation, which works in camera-image coordinates.
    var imagePoint: CGPoint = .zero
}

/// All detected points for one hand in one frame.
nonisolated struct HandPose: Sendable {
    var joints: [Joint: HandPoint]
    /// Where the camera was for this frame (needed for the 3D sweep).
    var camera: CameraSnapshot? = nil

    /// Below this, a point is too unreliable to draw.
    static let minConfidence: Float = 0.3
    /// At or above this, a point counts as "good" (drawn green).
    static let goodConfidence: Float = 0.6

    var goodPointCount: Int {
        joints.values.filter { $0.confidence >= Self.goodConfidence }.count
    }
}
