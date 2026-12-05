// Copyright 2024 TIER IV, Inc.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#ifndef AUTOWARE__MRM_HANDLER__MRM_HANDLER_CORE_HPP_
#define AUTOWARE__MRM_HANDLER__MRM_HANDLER_CORE_HPP_

// Autoware
#include <autoware_adapi_v1_msgs/msg/mrm_state.hpp>
#include <autoware_adapi_v1_msgs/msg/operation_mode_state.hpp>
#include <autoware_vehicle_msgs/msg/control_mode_report.hpp>
#include <autoware_vehicle_msgs/msg/hazard_lights_command.hpp>
#include <autoware_vehicle_msgs/msg/velocity_report.hpp>
#include <tier4_system_msgs/msg/mrm_behavior_status.hpp>
#include <tier4_system_msgs/msg/operation_mode_availability.hpp>
#include <tier4_system_msgs/srv/operate_mrm.hpp>
#include <safety_island_msgs/msg/hpc_heartbeat.hpp>

// nano-ros port: <rclcpp/rclcpp.hpp> -> rclcpp::Node (porting-notes 01). A
// component IS-A node since nano-ros 1f3b88aec; the timer pool is the base's
// template argument, so a node with one timer derives NodeWithTimers<1>.
#include <rclcpp/detail/component.hpp>
// component_node.hpp used to pull this in; component.hpp does not, and the
// rclcpp::Publisher<M> members below plus create_publisher_in need it complete.
#include <rclcpp/publisher.hpp>
// The freestanding parameter forwarders the declare_parameter helper below
// calls (rclcpp::Node hosts the same facade, but only under NROS_CPP_STD).
#include <rclcpp/node_parameters.hpp>

namespace autoware::mrm_handler
{

struct HazardLampPolicy
{
  bool emergency;
};

struct Param
{
  int64_t update_rate;
  double timeout_operation_mode_availability;
  double timeout_call_mrm_behavior;
  double timeout_cancel_mrm_behavior;
  bool use_emergency_holding;
  double timeout_emergency_recovery;
  bool use_pull_over;
  bool use_comfortable_stop;
  HazardLampPolicy turning_hazard_on{};
  // phase8-W7 demo extension (not upstream): the takeover request.
  bool use_takeover_request;
  double takeover_request_timeout;
  // phase8-W27 (not upstream): the INIT budget, seconds from construction.
  double init_timeout;
  // Not upstream (L4 N2, HPC_COMMAND_INVALID): the planner's output must keep
  // advancing. Seconds without a new trajectory tick (its sequence moved)
  // while AUTONOMOUS before the island declares the HPC's commands invalid;
  // 0 disables the check.
  double trajectory_tick_timeout;
  double init_status_window;
  double timeout_operation_mode_availability_idle;
  double mode_unavailable_debounce;
};

class MrmHandler : public ::rclcpp::NodeWithTimers<1>
{
public:
  explicit MrmHandler(::rclcpp::NodeHandle handle);

private:

  // nano-ros port: the parameter facade `ComponentNode` carried unconditionally
  // now lives on `rclcpp::Node` behind NROS_CPP_NODE_HOSTED, which nano-ros
  // phase-438 W2 made an opt-in (`NROS_CPP_STD`) this node cannot take: the
  // same sources build for Zephyr, whose minimal libcpp has no <memory> /
  // <string> / <vector>. Same shape, same store -- the freestanding forwarders
  // onto the executor's parameter server, which is what the retired facade
  // called too.
  template <typename T>
  T declare_parameter(const char * name, T default_value = T{})
  {
    const nros_cpp_node_t * h = ffi_handle();
    const ::rclcpp::Result r = ::rclcpp::detail::node_param_declare(h, name, default_value);
    // A launch-seeded parameter is declared before this ctor runs, so a
    // re-declare adopts the override instead of failing.
    if (!r.ok() && r.code() != ::rclcpp::ErrorCode::AlreadyExists) {
      set_error("declare_parameter", r.raw());
      return default_value;
    }
    T out{};
    const ::rclcpp::Result g = ::rclcpp::detail::node_param_get(h, name, out);
    if (!g.ok()) {
      set_error("declare_parameter(read-back)", g.raw());
      return default_value;
    }
    return out;
  }
  // type
  enum RequestType { CALL, CANCEL };

  // nano-ros port (porting-notes 14): autoware_utils::InterProcessPollingSubscriber
  // → plain member-callback subscriptions caching the latest sample + a has_
  // flag ("take_data" == read the cache). pull_over has no on-island operator;
  // its subscription and client are dropped (use_pull_over stays false).
  void onOperationModeAvailability(const tier4_system_msgs::msg::OperationModeAvailability & msg);
  void onVelocityStatus(const autoware_vehicle_msgs::msg::VelocityReport & msg);
  void onControlMode(const autoware_vehicle_msgs::msg::ControlModeReport & msg);
  void onComfortableStopStatus(const tier4_system_msgs::msg::MrmBehaviorStatus & msg);
  void onEmergencyStopStatus(const tier4_system_msgs::msg::MrmBehaviorStatus & msg);
  void onOperationModeState(const autoware_adapi_v1_msgs::msg::OperationModeState & msg);

  tier4_system_msgs::msg::OperationModeAvailability operation_mode_availability_{};
  bool has_operation_mode_availability_{false};
  // The chassis speed (/vehicle/status/velocity_status), not localization:
  // the standstill must be judged without the HPC (L4 N2/N4 read the same).
  float speed_mps_{0.0f};
  bool has_speed_{false};
  autoware_vehicle_msgs::msg::ControlModeReport control_mode_{};
  bool has_control_mode_{false};
  tier4_system_msgs::msg::MrmBehaviorStatus mrm_comfortable_stop_status_{};
  bool has_mrm_comfortable_stop_status_{false};
  tier4_system_msgs::msg::MrmBehaviorStatus mrm_emergency_stop_status_{};
  bool has_mrm_emergency_stop_status_{false};
  autoware_adapi_v1_msgs::msg::OperationModeState operation_mode_state_{};
  bool has_operation_mode_state_{false};

  // Publisher. phase8-W8a (demo trim, not upstream): the turn-indicator,
  // gear and emergency-holding publishers and the gear pass-through input are
  // gone; their only readers hold or default the same values without them
  // (safety_island.contract.yaml, "WHAT THE IMAGE LEAVES OUT").
  ::rclcpp::Publisher<autoware_vehicle_msgs::msg::HazardLightsCommand> pub_hazard_cmd_;
  ::rclcpp::Publisher<autoware_adapi_v1_msgs::msg::MrmState> pub_mrm_state_;
  // phase8-W7: /system/takeover_request/state. MrmBehaviorStatus reused
  // (AVAILABLE = idle, OPERATING = request on) so the island needs no new
  // message package.
  ::rclcpp::Publisher<tier4_system_msgs::msg::MrmBehaviorStatus> pub_takeover_request_state_;

  void publishHazardCmd();
  void publishMrmState();
  void publishTakeoverRequestState();

  autoware_adapi_v1_msgs::msg::MrmState mrm_state_{};

  // Clients — nano-ros POLL model (porting-notes 14): raw client storage +
  // send/try-recv; replies are drained on the next timer ticks instead of the
  // upstream 10 ms blocking future wait.
  ::rclcpp::ServiceClientStorage client_mrm_comfortable_stop_;
  ::rclcpp::ServiceClientStorage client_mrm_emergency_stop_;

  bool requestMrmBehavior(uint16_t mrm_behavior, RequestType request_type);
  void drainMrmClientReplies();

  // Parameters
  Param param_;

  // Start-up lifecycle (phase8-W27, replaces upstream's isDataReady() gate
  // and phase8-W10's join grace; docs/porting-notes.md 20). INIT from
  // construction until every required input is ESTABLISHED (phase8-W28;
  // publish nothing); RUN from then on, for good. INIT that outlasts
  // `init_timeout` enters RUN as an init FAILURE, which the state machine
  // treats like a lost availability stream until the inputs are established.
  enum class Phase { Init, Run };
  Phase phase_{Phase::Init};
  double stamp_boot_{0.0};
  bool has_stamp_init_log_{false};
  double stamp_init_log_{0.0};
  bool is_init_failed_{false};
  // phase11-S6: the board supervisor's safe-state output is latched (read at
  // each tick; island_supervisor.h). Always false off the board.
  bool is_supervisor_latched_{false};
  // One bit per required input, in this order (names: kRequiredInputNames).
  enum RequiredInput : uint32_t {
    INPUT_OPERATION_MODE_AVAILABILITY = 1u << 0,
    INPUT_OPERATION_MODE_STATE = 1u << 1,
    INPUT_COMFORTABLE_STOP_STATUS = 1u << 2,
    INPUT_EMERGENCY_STOP_STATUS = 1u << 3,
  };
  // phase8-W28: the last two arrivals of a periodic required input, for the
  // "established" rule (isEstablished() in the .cpp states it per input).
  struct Arrivals
  {
    uint8_t count{0};  // saturates at 2
    double prev{0.0};
    double last{0.0};
    void note(double t)
    {
      prev = last;
      last = t;
      if (count < 2) ++count;
    }
    void reset() { count = 0; }
  };
  Arrivals arrivals_operation_mode_availability_{};
  Arrivals arrivals_comfortable_stop_status_{};
  Arrivals arrivals_emergency_stop_status_{};
  bool isEstablished(const Arrivals & a, double window, double now) const;
  // Fills the required inputs never heard, and those heard but not yet
  // established (bitmasks of RequiredInput).
  void getUnestablishedInputs(uint32_t & never_heard, uint32_t & not_steady);
  bool updatePhase();
  bool isInputLost();
  void onTimer();

  // Heartbeat (porting-notes 05: double-seconds monotonic timestamps)
  double stamp_operation_mode_availability_{0.0};
  double stamp_current_operation_mode_become_unavailable_{0.0};
  bool has_stamp_current_operation_mode_become_unavailable_{false};
  bool is_operation_mode_availability_timeout{false};
  void checkOperationModeAvailabilityTimeout();

  // The trajectory freshness check (L4 N2's HPC_COMMAND_INVALID for the
  // planner): /si/in/trajectory_tick carries the HPC trajectory's sequence;
  // only an ADVANCE counts, so a stuck or repeating sender is stale too.
  // Armed by the first tick; latched for the drive cycle once it fires.
  void onTrajectoryTick(const safety_island_msgs::msg::HpcHeartbeat & msg);
  void checkTrajectoryTick();
  uint32_t trajectory_seq_{0};
  bool has_trajectory_tick_{false};
  double stamp_trajectory_advance_{0.0};
  bool is_trajectory_stale_{false};

  // The input gaps while driving (2026-12, the L4 reaction budget): how far
  // apart the island takes the heartbeat and the trajectory's advances, on
  // its own clock, into island_input_gaps (the .cpp). Sizes the timeouts.
  bool isDriving();
  double availabilityTimeout();
  // The current mode unavailable for longer than mode_unavailable_debounce (a
  // single false sample of Autoware's availability is not an ODD exit).
  bool isCurrentModeUnavailable();
  bool has_unavailable_since_{false};
  double stamp_unavailable_since_{0.0};
  double gap_prev_availability_{0.0};

  // Takeover request (phase8-W7 demo extension, not upstream; porting-notes).
  // Entered on the value fault while AUTONOMOUS, left on MANUAL (the driver
  // answered), on expiry (the MRM starts) or when the fault clears.
  bool is_takeover_requested_{false};
  bool is_takeover_request_expired_{false};
  double stamp_takeover_request_{0.0};
  bool updateTakeoverRequest(bool is_control_mode_autonomous);
  void clearTakeoverRequest(const char * why);

  // Algorithm
  bool is_emergency_holding_ = false;
  void transitionTo(const int new_state);
  void updateMrmState();
  void operateMrm();
  void handleFailedRequest();
  uint16_t getCurrentMrmBehavior();
  bool isStopped();
  bool isEmergency();
  bool isControlModeAutonomous();
  bool isComfortableStopStatusAvailable();
  bool isEmergencyStopStatusAvailable();
  bool isArrivedAtGoal();
  bool isAvailableCurrentOperationMode();
  uint8_t getCurrentOperationMode();
};

}  // namespace autoware::mrm_handler

#endif  // AUTOWARE__MRM_HANDLER__MRM_HANDLER_CORE_HPP_
