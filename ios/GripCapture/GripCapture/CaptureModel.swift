//
//  CaptureModel.swift
//  GripCapture
//
//  Shared state between the camera (ARKit) and the SwiftUI screen.
//  The camera code writes to it; the UI reads from it and updates automatically.
//

import Observation

@Observable
final class CaptureModel {
    /// Human-readable ARKit tracking status, e.g. "Tracking" or "Moving too fast".
    var trackingStatus: String = "Starting…"
    /// True when ARKit knows where the phone is in space (needed later for the 3D sweep).
    var isTrackingGood: Bool = false
    /// How many camera frames per second ARKit is delivering.
    var framesPerSecond: Int = 0
    /// Latest detected hand, in screen coordinates (nil = no hand in view).
    var hand: HandPose?
}
