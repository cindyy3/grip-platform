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

            // Status bar: ARKit tracking state + frame rate
            HStack(spacing: 8) {
                Circle()
                    .fill(model.isTrackingGood ? Color.green : Color.orange)
                    .frame(width: 10, height: 10)
                Text(model.trackingStatus)
                Spacer()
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
}

// No #Preview: the camera only works on a real iPhone, not in Xcode's preview canvas.
