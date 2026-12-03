#!/usr/bin/env python3
import cv2
import numpy as np
import pyrealsense2 as rs
import zmq
import json
import sys

# =========================================================
# DEPTH TRACKER (Temporal Smoothing & Consistency)
# =========================================================
class DepthTracker:
    def __init__(self):
        # Stores history for each point index (0 and 1)
        self.history = {} 
        
    def update(self, pt_idx, u, v, new_depth):
        if pt_idx not in self.history:
            self.history[pt_idx] = {'depth': new_depth, 'u': u, 'v': v}
            return new_depth
            
        prev = self.history[pt_idx]
        
        # Calculate pixel distance to see if the user clicked a completely new object
        dist_px = np.sqrt((u - prev['u'])**2 + (v - prev['v'])**2)
        if dist_px > 40: # If moved more than 40 pixels, reset tracking
            self.history[pt_idx] = {'depth': new_depth, 'u': u, 'v': v}
            return new_depth
            
        prev_depth = prev['depth']
        
        # Consistency Check: Reject sudden depth jumps (>25cm)
        if abs(new_depth - prev_depth) > 0.25:
            print(f"⚠️ Depth jump detected ({prev_depth:.3f}m -> {new_depth:.3f}m). Rejecting and using previous.")
            new_depth = prev_depth
            
        # Exponential Moving Average (EMA) for Smoothing
        alpha = 0.6
        smoothed = (alpha * new_depth) + ((1 - alpha) * prev_depth)
        
        self.history[pt_idx] = {'depth': smoothed, 'u': u, 'v': v}
        return smoothed

# =========================================================
# ROBUST DEPTH SEARCH ALGORITHM
# =========================================================
def get_robust_depth(depth_frame, u, v, max_radius=15):
    """
    Progressively searches around (u,v) for valid depth. 
    Returns: (final_depth, best_u, best_v)
    """
    raw_depth = depth_frame.get_distance(u, v)
    print(f"\n📍 Clicked pixel: ({u}, {v}) | Raw depth: {raw_depth:.3f}m")
    
    # Radii corresponding approximately to 3x3, 5x5, 7x7, 9x9, 11x11, 15x15, 31x31
    radii_steps = [1, 2, 3, 4, 5, 7, 15] 
    
    width = depth_frame.get_width()
    height = depth_frame.get_height()
    
    for r in radii_steps:
        valid_samples = []
        
        # Determine search window boundaries
        x_min = max(0, u - r)
        x_max = min(width - 1, u + r)
        y_min = max(0, v - r)
        y_max = min(height - 1, v + r)
        
        for x in range(x_min, x_max + 1):
            for y in range(y_min, y_max + 1):
                d = depth_frame.get_distance(x, y)
                if 0.1 <= d <= 5.0:  # Valid range (10cm to 5m)
                    # Calculate distance to clicked pixel
                    dist = np.sqrt((x - u)**2 + (y - v)**2)
                    valid_samples.append((dist, d, x, y))
                    
        if valid_samples:
            # Sort by distance to the clicked pixel (prioritize closer pixels)
            valid_samples.sort(key=lambda item: item[0])
            
            # Dynamic Minimum Samples: 
            # Require more for small radii to be confident, but get more tolerant as radius expands.
            min_required = max(1, 5 - (r // 2)) 
            
            if len(valid_samples) >= min_required:
                # Use only the closest N samples to avoid background/foreground interference
                closest_samples = valid_samples[:min(len(valid_samples), max(5, min_required*2))]
                
                depths = [s[1] for s in closest_samples]
                median_depth = float(np.median(depths))
                
                # CHANGED: Use the median to identify the most representative valid pixel.
                # This ensures the returned depth exactly matches the returned coordinates.
                best_sample = min(closest_samples, key=lambda s: abs(s[1] - median_depth))
                best_depth = best_sample[1]
                best_u = best_sample[2]
                best_v = best_sample[3]
                
                # CHANGED: Added debug prints to monitor pixel shifting and background jumping
                print(f"Clicked : ({u}, {v})")
                print(f"Selected: ({best_u}, {best_v})")
                print(f"Depth   : {best_depth:.3f} m")
                print(f"✅ Valid Neighbors: {len(valid_samples)} | Search Radius: {r}")
                    
                return best_depth, best_u, best_v

    print(f"❌ Depth search failed completely up to radius {radii_steps[-1]}")
    return 0.0, u, v

# =========================================================
# ZMQ SERVER SETUP
# =========================================================
context = zmq.Context()
socket = context.socket(zmq.REP)  
socket.bind("tcp://0.0.0.0:5555") 

# =========================================================
# REALSENSE INITIALIZATION
# =========================================================
pipeline = rs.pipeline()
config = rs.config()
config.enable_stream(rs.stream.depth, 640, 480, rs.format.z16, 30)
config.enable_stream(rs.stream.color, 640, 480, rs.format.bgr8, 30)

try:
    profile = pipeline.start(config)
except Exception as e:
    print("❌ Failed to start RealSense pipeline:", e)
    sys.exit(1)

align = rs.align(rs.stream.color)

# Setup Filters
spatial_filter = rs.spatial_filter()
temporal_filter = rs.temporal_filter()
hole_filling_filter = rs.hole_filling_filter()

tracker = DepthTracker()

print("✅ Jetson Server Running. Waiting for HRI Client...")

try:
    while True:
        try:
            frames = pipeline.wait_for_frames(timeout_ms=50)
        except RuntimeError:
            frames = None

        try:
            message = socket.recv_json(flags=zmq.NOBLOCK)
            client_connected = True
        except zmq.Again:
            message = {}
            client_connected = False

        if frames is not None:
            # 1. Align frames
            aligned_frames = align.process(frames)
            raw_depth_frame = aligned_frames.get_depth_frame()
            color_frame = aligned_frames.get_color_frame()
            
            if raw_depth_frame and color_frame:
                # 2. Apply Filters to Depth (Smoothing & Hole Filling)
                # Note: Filters return generic rs.frame objects
                filtered_frame = spatial_filter.process(raw_depth_frame)
                filtered_frame = temporal_filter.process(filtered_frame)
                filtered_frame = hole_filling_filter.process(filtered_frame)
                
                # 3. Convert generic frame back to depth_frame to restore .get_distance()
                depth_frame = filtered_frame.as_depth_frame()
                
                # 4. Verify conversion was successful
                if not depth_frame:
                    print("⚠️ Warning: Failed to cast filtered frame back to depth_frame. Skipping frame.")
                    depth_frame = raw_depth_frame # Fallback to unfiltered depth to prevent crash
                
                color_image = np.asanyarray(color_frame.get_data())

        if client_connected:
            if frames is None or not depth_frame or not color_frame:
                socket.send_multipart([b"{}", b""])
                continue

            clicked_pixels = message.get("click")
            reply_dict = {"xyz": None}

            if clicked_pixels is not None and isinstance(clicked_pixels, list) and len(clicked_pixels) == 2:
                try:
                    intr = depth_frame.profile.as_video_stream_profile().intrinsics
                    points_3d = []
                    valid = True
                    
                    for idx, (u, v) in enumerate(clicked_pixels):
                        # Execute robust progressive search
                        final_depth, best_u, best_v = get_robust_depth(depth_frame, u, v)
                        
                        if final_depth > 0.0:
                            # Apply jump rejection and EMA smoothing
                            # CHANGED: Pass best_u, best_v to the tracker instead of original u, v 
                            # so temporal filtering follows the real measurement location.
                            smoothed_depth = tracker.update(idx, best_u, best_v, final_depth)
                            
                            # Deproject using the reliable pixel found and its exact corresponding smoothed depth
                            Xc, Yc, Zc = rs.rs2_deproject_pixel_to_point(intr, [best_u, best_v], smoothed_depth)
                            points_3d.append([Xc * 1000.0, Yc * 1000.0, Zc * 1000.0])
                        else:
                            valid = False
                            
                            # 📸 Generate Debug Image for Failure
                            debug_img = color_image.copy()
                            max_r = 15
                            cv2.rectangle(debug_img, (max(0, u-max_r), max(0, v-max_r)), (min(640, u+max_r), min(480, v+max_r)), (0, 0, 255), 2)
                            cv2.drawMarker(debug_img, (u, v), (0, 0, 255), cv2.MARKER_CROSS, 20, 2)
                            cv2.imwrite(f'debug_failed_click_{idx}.jpg', debug_img)
                            print(f"📸 Saved diagnostic image to 'debug_failed_click_{idx}.jpg'")
                            break
                    
                    if valid:
                        reply_dict["points"] = points_3d
                        print(f"🎯 Deprojected 3D Points: {points_3d}")
                    else:
                        reply_dict["error"] = "Valid depth could not be resolved at clicked pixel."
                        print("❌ Error: Valid depth could not be resolved. Sent error to client.")
                        
                except Exception as e:
                    print(f"❌ Error processing click points: {e}")
                    reply_dict["error"] = f"RealSense deprojection failed: {str(e)}"

            # Package and send color image back
            encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), 80]
            _, buffer = cv2.imencode('.jpg', color_image, encode_param)

            reply_meta = json.dumps(reply_dict).encode('utf-8')
            socket.send_multipart([reply_meta, buffer.tobytes()])

except KeyboardInterrupt:
    pass
finally:
    print("\n🛑 Stopping server...")
    pipeline.stop()
    socket.close()
    context.term()
    cv2.destroyAllWindows()