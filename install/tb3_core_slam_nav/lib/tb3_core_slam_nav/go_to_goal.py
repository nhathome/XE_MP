#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ĐIỀU KHIỂN ROBOT ĐI TỪ ĐIỂM A ĐẾN ĐIỂM B & ĐO ĐỘ ỔN ĐỊNH (NCKH)
"""

import sys
import math
import time
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.qos import qos_profile_sensor_data
from nav2_msgs.action import NavigateToPose
from action_msgs.msg import GoalStatus
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan
from tf2_ros import Buffer, TransformListener


class AtoBNavigator(Node):
    def __init__(self, goal_x: float, goal_y: float, goal_yaw: float = 0.0):
        super().__init__('a_to_b_navigator')
        self.goal_x = goal_x
        self.goal_y = goal_y
        self.goal_yaw = goal_yaw

        self.tracking = False
        self.done = False
        self.start_time = None
        self.total_distance = 0.0
        self.prev_odom_pos = None
        self.min_obstacle_dist = float('inf')

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        self.odom_sub = self.create_subscription(
            Odometry, '/odometry/filtered', self.odom_callback, 10
        )
        self.scan_sub = self.create_subscription(
            LaserScan, '/scan', self.scan_callback, qos_profile=qos_profile_sensor_data
        )
        self.client = ActionClient(self, NavigateToPose, 'navigate_to_pose')

    def get_map_pose(self):
        try:
            trans = self.tf_buffer.lookup_transform('map', 'base_footprint', rclpy.time.Time())
            return trans.transform.translation.x, trans.transform.translation.y
        except Exception:
            return None

    def odom_callback(self, msg: Odometry):
        if not self.tracking:
            return
        x = msg.pose.pose.position.x
        y = msg.pose.pose.position.y
        if self.prev_odom_pos is not None:
            self.total_distance += math.hypot(x - self.prev_odom_pos[0], y - self.prev_odom_pos[1])
        self.prev_odom_pos = (x, y)

    def scan_callback(self, msg: LaserScan):
        if not self.tracking:
            return
        valid = [d for d in msg.ranges if not math.isnan(d) and not math.isinf(d)
                 and msg.range_min <= d <= msg.range_max]
        if valid:
            d_min = min(valid)
            if d_min < self.min_obstacle_dist:
                self.min_obstacle_dist = d_min

    def wait_and_send_goal(self):
        self.get_logger().info('Đang chờ Nav2 Action Server (A* + DWB) sẵn sàng...')
        if not self.client.wait_for_server(timeout_sec=30.0):
            self.get_logger().error('Không kết nối được tới Nav2! Hãy chắc chắn mô phỏng đang chạy.')
            self.done = True
            return

        t_end = time.time() + 1.0
        while time.time() < t_end and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.1)

        pose_a = self.get_map_pose()
        if pose_a is not None:
            self.get_logger().info(f'Vị trí xuất phát (Điểm A): x={pose_a[0]:.2f}m, y={pose_a[1]:.2f}m')

        goal_msg = NavigateToPose.Goal()
        goal_msg.pose.header.frame_id = 'map'
        goal_msg.pose.header.stamp = self.get_clock().now().to_msg()
        goal_msg.pose.pose.position.x = float(self.goal_x)
        goal_msg.pose.pose.position.y = float(self.goal_y)
        goal_msg.pose.pose.orientation.z = math.sin(self.goal_yaw * 0.5)
        goal_msg.pose.pose.orientation.w = math.cos(self.goal_yaw * 0.5)

        self.get_logger().info(f'>> Gửi lệnh điều hướng tới Điểm B: x={self.goal_x:.2f}m, y={self.goal_y:.2f}m')
        self.tracking = True
        self.start_time = time.time()

        send_future = self.client.send_goal_async(goal_msg, feedback_callback=self.feedback_cb)
        send_future.add_done_callback(self.goal_response_cb)

    def goal_response_cb(self, future):
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().error('Điểm đích B bị Nav2 từ chối (có thể trùng vật cản)!')
            self.tracking = False
            self.done = True
            return
        self.get_logger().info('Nav2 đã chấp nhận mục tiêu! Robot đang lập đường A* và bám quỹ đạo DWB...')
        result_future = goal_handle.get_result_async()
        result_future.add_done_callback(self.result_cb)

    def feedback_cb(self, feedback_msg):
        dist = feedback_msg.feedback.distance_remaining
        now = time.time()
        if not hasattr(self, '_last_print') or (now - self._last_print) > 2.5:
            self.get_logger().info(f'   Khoảng cách còn lại tới B: {dist:.2f} m')
            self._last_print = now

    def result_cb(self, future):
        self.tracking = False
        elapsed = time.time() - self.start_time
        status = future.result().status

        pose_end = self.get_map_pose()
        pos_error = (
            math.hypot(pose_end[0] - self.goal_x, pose_end[1] - self.goal_y)
            if pose_end is not None else -1.0
        )

        self.get_logger().info('================= BÁO CÁO ĐIỀU HƯỚNG A -> B =================')
        if status == GoalStatus.STATUS_SUCCEEDED:
            self.get_logger().info('Trạng thái:               THÀNH CÔNG (Đã tới Điểm B)')
        else:
            self.get_logger().warn(f'Trạng thái:               CHƯA TỚI ĐÍCH (Mã: {status})')
        self.get_logger().info(f'Thời gian di chuyển:      {elapsed:.2f} giây')
        self.get_logger().info(f'Quãng đường thực tế:      {self.total_distance:.2f} m')
        if self.min_obstacle_dist < float('inf'):
            self.get_logger().info(f'Khoảng cách cản gần nhất: {self.min_obstacle_dist:.2f} m')
        if pos_error >= 0.0:
            self.get_logger().info(f'Sai số dừng tại đích B:   {pos_error:.3f} m')
        self.get_logger().info('==============================================================')
        self.done = True


def main(args=None):
    rclpy.init(args=args)
    # Điểm B mặc định (0.55, 0.55) nằm ở vùng trống giữa các trụ vật cản trong turtlebot3_world
    gx = float(sys.argv[1]) if len(sys.argv) >= 2 else 0.55
    gy = float(sys.argv[2]) if len(sys.argv) >= 3 else 0.55
    gyaw = float(sys.argv[3]) if len(sys.argv) >= 4 else 0.0

    node = AtoBNavigator(gx, gy, gyaw)
    try:
        node.wait_and_send_goal()
        while rclpy.ok() and not node.done:
            rclpy.spin_once(node, timeout_sec=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()


    