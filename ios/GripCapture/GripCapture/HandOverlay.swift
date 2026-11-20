//
//  HandOverlay.swift
//  GripCapture
//
//  Draws the detected hand on top of the camera: lines along each finger and
//  a dot per point. Green = confident, yellow = unsure.
//  Also draws the pen line, and handles placing the pen ends.
//
//  Placing works like this: touch and slide, a crosshair appears a little
//  ABOVE your finger (so your finger doesn't hide the target), let go to place.
//  The touch is handled by this same view that draws, so the touch position
//  and the drawing always use the same coordinates.
//

import SwiftUI

struct HandOverlay: View {
    let hand: HandPose?
    var penTip: CGPoint? = nil
    var penEnd: CGPoint? = nil
    /// When true, touches place pen ends instead of passing through.
    var isPlacing: Bool = false
    /// Called with the crosshair position when the finger lifts.
    var onPlace: ((CGPoint) -> Void)? = nil

    /// Where the crosshair is while the finger is down (nil = not placing right now).
    @State private var crosshair: CGPoint?
    /// How far above the finger the crosshair sits, in points (~9 mm).
    private let lift: CGFloat = 50

    var body: some View {
        Canvas { context, _ in
            if let hand {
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

            // Pen line + markers
            if let penTip, let penEnd {
                var line = Path()
                line.move(to: penTip)
                line.addLine(to: penEnd)
                context.stroke(line, with: .color(.orange), style: StrokeStyle(lineWidth: 3, dash: [8, 6]))
            }
            for point in [penTip, penEnd].compactMap({ $0 }) {
                let r: CGFloat = 10
                let rect = CGRect(x: point.x - r, y: point.y - r, width: r * 2, height: r * 2)
                context.stroke(Path(ellipseIn: rect), with: .color(.orange), lineWidth: 3)
            }

            // Crosshair while placing
            if let c = crosshair {
                var cross = Path()
                cross.move(to: CGPoint(x: c.x - 18, y: c.y))
                cross.addLine(to: CGPoint(x: c.x + 18, y: c.y))
                cross.move(to: CGPoint(x: c.x, y: c.y - 18))
                cross.addLine(to: CGPoint(x: c.x, y: c.y + 18))
                context.stroke(cross, with: .color(.black.opacity(0.6)), lineWidth: 4)
                context.stroke(cross, with: .color(.white), lineWidth: 2)
                let ring = CGRect(x: c.x - 10, y: c.y - 10, width: 20, height: 20)
                context.stroke(Path(ellipseIn: ring), with: .color(.orange), lineWidth: 2)
            }
        }
        .contentShape(Rectangle())
        .gesture(placeGesture, including: isPlacing ? .all : .none)
        .allowsHitTesting(isPlacing)
    }

    private var placeGesture: some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .local)
            .onChanged { value in
                crosshair = CGPoint(x: value.location.x,
                                    y: max(0, value.location.y - lift))
            }
            .onEnded { _ in
                if let c = crosshair { onPlace?(c) }
                crosshair = nil
            }
    }
}
