package com.example.photoviewer;

import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageView;
import android.widget.TextView;
import androidx.recyclerview.widget.RecyclerView;
import java.util.List;
import java.util.concurrent.Future;
import java.util.function.Consumer;

final class EventAdapter extends RecyclerView.Adapter<EventAdapter.Row> {
    interface PhotoLoader {
        Future<?> load(ImageView view, EventRecord event);
    }

    private final List<EventRecord> events;
    private final PhotoLoader photos;
    private final Consumer<EventRecord> select;

    EventAdapter(List<EventRecord> events, PhotoLoader photos, Consumer<EventRecord> select) {
        this.events = events;
        this.photos = photos;
        this.select = select;
    }

    static final class Row extends RecyclerView.ViewHolder {
        final ImageView photo;
        final TextView title, summary;
        Future<?> pending;
        Row(View view) {
            super(view);
            photo = view.findViewById(R.id.photo);
            title = view.findViewById(R.id.title);
            summary = view.findViewById(R.id.summary);
        }
        void clear() {
            if (pending != null) pending.cancel(true);
            photo.setTag(null);
            photo.setImageDrawable(null);
        }
    }

    @Override public Row onCreateViewHolder(ViewGroup parent, int type) {
        return new Row(LayoutInflater.from(parent.getContext()).inflate(R.layout.event_row, parent, false));
    }
    @Override public void onBindViewHolder(Row row, int position) {
        row.clear();
        EventRecord event = events.get(position);
        row.title.setText(event.title);
        row.summary.setText(event.summary());
        row.itemView.setOnClickListener(v -> select.accept(event));
        row.pending = photos.load(row.photo, event);
    }
    @Override public void onViewRecycled(Row row) {
        row.clear();
        super.onViewRecycled(row);
    }
    @Override public int getItemCount() { return events.size(); }
}
