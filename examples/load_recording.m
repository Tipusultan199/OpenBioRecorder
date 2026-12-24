% Opens the MATLAB export of a recording.
% Make the file on the Recordings page of the app (Make files > MATLAB) or with:
%     openbiorecorder export FOLDER --to mat

file = 'P01_2026-12-24_10-15-00.mat';
r = load(file);

fprintf('%s, %s, %.1f s\n', r.info.study, r.info.participant, r.info.duration_s);

% every sensor has its own times, all counted from the start of the recording
plot(r.emg.time_s, r.emg.data(:, 1));
xlabel('Time (s)');
ylabel(sprintf('%s (%s)', r.emg.channels{1}, r.emg.units{1}));

% the EMG of every trial
for k = 1:numel(r.trials.start_s)
    inside = r.emg.time_s >= r.trials.start_s(k) & r.emg.time_s < r.trials.end_s(k);
    emg = r.emg.data(inside, :);
    fprintf('Trial %d, %s: %d samples\n', r.trials.trial(k), r.trials.task{k}, size(emg, 1));
end
