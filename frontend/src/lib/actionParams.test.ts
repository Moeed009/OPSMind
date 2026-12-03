import { describe, expect, it } from 'vitest';
import {
  actionFields,
  paramsForAction,
  readActionField,
  tidyListText,
  writeActionField,
} from './actionParams';

const field = (action: string, key: string) => actionFields(action).find((f) => f.key === key)!;

describe('action params', () => {
  it('edits the Slack message the dispatcher actually sends', () => {
    const message = field('slack.post_message', 'message');
    const params = { channel: '#ops', message: 'old', body: 'stale' };
    expect(readActionField(params, message)).toBe('old');
    expect(writeActionField(params, message, 'new')).toEqual({ channel: '#ops', message: 'new' });
  });

  it('stores attendees as the objects Google Calendar expects', () => {
    const attendees = field('google_calendar.create_event', 'attendees');
    const text = tidyListText(attendees, 'a@x.com, b@x.com,');
    const params = writeActionField({}, attendees, text);
    expect(params).toEqual({ attendees: [{ email: 'a@x.com' }, { email: 'b@x.com' }] });
    expect(readActionField(params, attendees)).toBe('a@x.com,b@x.com');
  });

  it('keeps partial list input while typing and blank row cells', () => {
    const values = field('sheets.append_row', 'values');
    expect(readActionField(writeActionField({}, values, 'a, '), values)).toBe('a, ');
    expect(tidyListText(values, 'a, ,b')).toBe('a,,b');
  });

  it('leaves structured values it cannot represent alone', () => {
    const values = field('sheets.append_row', 'values');
    expect(readActionField({ values: [['a'], ['b']] }, values)).toBeNull();
    const attendees = field('google_calendar.create_event', 'attendees');
    expect(readActionField({ attendees: [{ email: 'a@x.com', optional: true }] }, attendees)).toBeNull();
  });

  it('drops old fields but keeps unknown params when the action changes', () => {
    expect(
      paramsForAction(
        { body: 'hi', subject: 's', connection_id: 'c' },
        'gmail.send_email',
        'hubspot.update_ticket',
      ),
    ).toEqual({ subject: 's', connection_id: 'c' });
  });
});
