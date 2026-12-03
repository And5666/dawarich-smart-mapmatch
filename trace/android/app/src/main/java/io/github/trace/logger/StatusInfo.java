package io.github.trace.logger;

/** Self-test result, sent in every upload's "status" and shown on the Status tab. */
final class StatusInfo {
    String appVersion = "";
    String started = "";
    int queue;
    boolean significantMotion, sigWakeup, stepDetector, stepCounter, networkProvider;
    int gnssBatchSize;
    boolean fineLocation, backgroundLocation, activityRecognition, notifications, batteryUnrestricted;

    String toJson() {
        Json.Obj sensors = new Json.Obj()
                .bool("significant_motion", significantMotion).bool("sig_wakeup", sigWakeup)
                .bool("step_detector", stepDetector).bool("step_counter", stepCounter)
                .lng("gnss_batch_size", gnssBatchSize).bool("network_provider", networkProvider);
        Json.Obj perms = new Json.Obj()
                .bool("fine_location", fineLocation).bool("background_location", backgroundLocation)
                .bool("activity_recognition", activityRecognition).bool("notifications", notifications)
                .bool("battery_unrestricted", batteryUnrestricted);
        return new Json.Obj().str("app_version", appVersion).str("started", started).lng("queue", queue)
                .raw("sensors", sensors.toString()).raw("permissions", perms.toString()).toString();
    }
}
