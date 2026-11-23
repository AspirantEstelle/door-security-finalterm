package com.example.photoviewer;

import android.app.Activity;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.MediaController;
import android.widget.RadioGroup;
import android.widget.TextView;
import android.widget.VideoView;
import androidx.recyclerview.widget.LinearLayoutManager;
import androidx.recyclerview.widget.RecyclerView;

import java.io.IOException;
import java.net.URI;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.function.Consumer;

public final class MainActivity extends Activity {
    // Retained in memory across rotation. Process death requires a fresh login.
    private static final class Session {
        FeedClient api;
        boolean longOnly;
        UUID selected;
    }

    private Session session;
    private ExecutorService workers;
    private int generation;
    private VideoView player;
    private MediaController controls;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        session = (Session) getLastNonConfigurationInstance();
        if (session == null) session = new Session();
        if (session.api == null) showLogin("");
        else if (session.selected == null) showFeed();
        else showDetail(session.selected);
    }

    @Override public Object onRetainNonConfigurationInstance() { return session; }

    private void page(int layout) {
        clearPage();
        workers = Executors.newFixedThreadPool(4);
        setContentView(layout);
        android.view.ViewGroup content = findViewById(android.R.id.content);
        content.getChildAt(0).setSaveFromParentEnabled(false);
        content.setOnApplyWindowInsetsListener((view, insets) -> {
            android.graphics.Insets padding = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            view.setPadding(padding.left, padding.top, padding.right, padding.bottom);
            return insets;
        });
        content.requestApplyInsets();
    }

    private void clearPage() {
        generation++;
        if (workers != null) workers.shutdownNow();
        if (controls != null) controls.hide();
        if (player != null) {
            player.setOnPreparedListener(null);
            player.setOnErrorListener(null);
            player.stopPlayback();
        }
        player = null;
        controls = null;
    }

    private <T> Future<?> request(Callable<T> work, Consumer<T> success, Consumer<Exception> failure) {
        final int page = generation;
        return workers.submit(() -> {
            try {
                T result = work.call();
                runOnUiThread(() -> { if (page == generation) success.accept(result); });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (page != generation) return;
                    if (session.api != null && statusCode(e) == 401) logout("인증이 만료되었습니다. 다시 로그인해 주세요.");
                    else failure.accept(e);
                });
            }
        });
    }

    private static int statusCode(Exception e) {
        return e instanceof FeedClient.HttpError ? ((FeedClient.HttpError) e).status : 0;
    }

    private void status(String message) {
        ((TextView) findViewById(R.id.status)).setText(message);
    }

    private void problem(Exception error) {
        if (statusCode(error) == 404) status("만료되었거나 삭제된 사건입니다. 목록에서 새로고침해 주세요.");
        else if (error instanceof FeedClient.HttpError) status("서버 요청에 실패했습니다 (" + error.getMessage() + "). 다시 시도해 주세요.");
        else if (error instanceof IOException) status("자료를 불러오지 못했습니다. 연결 상태를 확인한 뒤 다시 시도해 주세요.");
        else status("서버 응답을 읽을 수 없습니다.");
    }

    private void logout(String message) {
        session = new Session();
        showLogin(message);
    }

    private void showLogin(String message) {
        page(R.layout.login);
        EditText server = findViewById(R.id.server);
        EditText account = findViewById(R.id.account);
        EditText password = findViewById(R.id.password);
        Button login = findViewById(R.id.login);
        server.setText(getPreferences(MODE_PRIVATE).getString("origin", "http://10.0.2.2:8000"));
        status(message);
        login.setOnClickListener(v -> {
            URI origin;
            try { origin = FeedClient.serverAddress(server.getText().toString()); }
            catch (IllegalArgumentException invalid) { status("올바른 서버 주소를 입력해 주세요. 외부 서버는 HTTPS 주소가 필요합니다."); return; }
            String username = account.getText().toString().trim();
            String secret = password.getText().toString();
            if (username.isEmpty() || secret.isEmpty()) { status("사용자 이름과 비밀번호를 입력해 주세요."); return; }
            login.setEnabled(false);
            status("로그인 중…");
            request(() -> FeedClient.login(origin, username, secret), api -> {
                password.setText("");
                getPreferences(MODE_PRIVATE).edit().putString("origin", origin.toString()).apply();
                session.api = api;
                showFeed();
            }, e -> {
                login.setEnabled(true);
                if (statusCode(e) == 400 || statusCode(e) == 401) status("사용자 이름 또는 비밀번호를 확인해 주세요.");
                else problem(e);
            });
        });
    }

    private void accountBar() {
        ((TextView) findViewById(R.id.account_label)).setText(session.api.username + "  ·  " + session.api.origin.getAuthority());
        findViewById(R.id.logout).setOnClickListener(v -> logout("로그아웃했습니다."));
    }

    private void showFeed() {
        session.selected = null;
        page(R.layout.feed);
        accountBar();
        RadioGroup filter = findViewById(R.id.filters);
        filter.check(session.longOnly ? R.id.long_events : R.id.all);
        filter.setOnCheckedChangeListener((group, id) -> {
            session.longOnly = id == R.id.long_events;
            showFeed();
        });
        findViewById(R.id.refresh).setOnClickListener(v -> showFeed());
        RecyclerView list = findViewById(R.id.events);
        list.setLayoutManager(new LinearLayoutManager(this));
        status("목록을 불러오는 중…");
        FeedClient api = session.api;
        boolean longOnly = session.longOnly;
        request(() -> api.list(longOnly), events -> {
            if (events.isEmpty()) status(longOnly ? "10초 이상 감지된 사건이 없습니다." : "아직 등록된 사건이 없습니다.");
            else status("사건 " + events.size() + "건");
            list.setAdapter(new EventAdapter(events, (view, event) -> photo(view, event, 480), event -> showDetail(event.id)));
        }, this::problem);
    }

    private Future<?> photo(ImageView view, EventRecord event, int maxDimension) {
        FeedClient api = session.api;
        // A recycled row can receive an older request for the same event.
        Object ticket = new Object();
        view.setTag(ticket);
        return request(() -> api.thumbnail(event, maxDimension),
                image -> { if (ticket == view.getTag()) view.setImageBitmap(image); },
                e -> { if (ticket == view.getTag()) problem(e); });
    }

    private void showDetail(UUID id) {
        session.selected = id;
        page(R.layout.detail);
        accountBar();
        findViewById(R.id.back).setOnClickListener(v -> showFeed());
        Button play = findViewById(R.id.play);
        play.setEnabled(false);
        status("사건을 불러오는 중…");
        FeedClient api = session.api;
        request(() -> api.detail(id), event -> {
            ((TextView) findViewById(R.id.title)).setText(event.title);
            ((TextView) findViewById(R.id.summary)).setText(event.summary());
            photo(findViewById(R.id.photo), event, 1200);
            status("");
            play.setEnabled(true);
            play.setOnClickListener(v -> play(event));
            play(event);
        }, this::problem);
    }

    private void play(EventRecord event) {
        FeedClient api = session.api;
        URI uri;
        try { uri = api.mediaUrl(event.clipUrl); }
        catch (Exception e) { problem(e); return; }
        final int page = generation;
        VideoView video = findViewById(R.id.video);
        player = video;
        if (controls == null) controls = new MediaController(this);
        video.setMediaController(controls);
        video.setVisibility(View.VISIBLE);
        status("영상을 여는 중…");
        video.setOnPreparedListener(mp -> { if (page == generation) status(""); });
        video.setOnErrorListener((mp, what, extra) -> {
            if (page == generation) {
                status("영상 연결을 확인하는 중…");
                request(() -> { api.checkClip(event.clipUrl); return true; },
                        ignored -> status("이 기기에서 영상을 재생할 수 없습니다."), this::problem);
            }
            return true;
        });
        video.setVideoURI(Uri.parse(uri.toString()), api.playbackHeaders());
        video.start();
        video.post(() -> video.requestRectangleOnScreen(new android.graphics.Rect(0, 0, video.getWidth(), video.getHeight())));
    }

    @Override public void onBackPressed() {
        if (session.selected != null) showFeed();
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        clearPage();
        super.onDestroy();
    }
}
