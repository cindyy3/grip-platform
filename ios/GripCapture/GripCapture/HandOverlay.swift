//
//  HandOverlay.swift
//  GripCapture
//
//  Draws the detected hand on top of the camera: lines along each finger and
//  a dot per point. Green = confident, yellow = unsure.
//

import SwiftUI

struct HandOverlay: View {
    let hand: HandPose?

    var body: some View {
        Canvas { context, _ in
            guard let hand else { return }

            // Finger lines (only between two points we actually have)
            for finger in Joint.fingers {
                for (a, b) in zip(finger, finger.dropFirst()) {
                    guard let p = hand.joints[a], let q = hand.joints[b] else { continue }
                    var line = Path()
                    line.move(to: p.location)
                    line.addLine(to: q.location)
                    context.stroke(line, with: .color(.white.opacity(0.7)), lineWidth: 2)
                }
            }

            // Dots
            for (joint, point) in hand.joints {
                let r: CGFloat = joint.isTip ? 7 : 5
                let rect = CGRect(x: point.location.x - r, y: point.location.y - r,
                                  width: r * 2, height: r * 2)
                let color: Color = point.confidence >= HandPose.goodConfidence ? .green : .yellow
                context.fill(Path(ellipseIn: rect), with: .color(color))
            }
        }
        .allowsHitTesting(false)
    }
}
