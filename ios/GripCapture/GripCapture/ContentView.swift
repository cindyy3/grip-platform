//
//  ContentView.swift
//  GripCapture
//
//  Created by Cindy Yang on 11/19/26.
//

import SwiftUI

struct ContentView: View {
    @State private var model = CaptureModel()

    var body: some View {
        ZStack(alignment: .top) {
            CameraView(model: model)
                .ignoresSafeArea()

            HandOverlay(hand: model.hand)
                .ignoresSafeArea()

            // Status bar: ARKit tracking state, hand points, frame rate
            HStack(spacing: 8) {
                Circle()
                    .fill(model.isTrackingGood ? Color.green : Color.orange)
                    .frame(width: 10, height: 10)
                Text(model.trackingStatus)
                Spacer()
                Text(handStatus)
                    .monospacedDigit()
                Text("\(model.framesPerSecond) fps")
                    .monospacedDigit()
            }
            .font(.footnote.weight(.medium))
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(.ultraThinMaterial, in: Capsule())
            .padding()
        }
    }

    private var handStatus: String {
        guard let hand = model.hand else { return "No hand" }
        return "\(hand.goodPointCount)/21 pts"
    }
}

// No #Preview: the camera only works on a real iPhone, not in Xcode's preview canvas.
