import { type AnsweredMessage, useApi, withParams } from "../api";
import { Loaded, PageTitle } from "../parts";
import { useRun } from "../session";
import { BANKS, say, time } from "../words";

export function AnsweredMessages() {
  const { run, live } = useRun();
  const messages = useApi<AnsweredMessage[]>(withParams("/messages", { run: run?.id }), live);
  return (
    <>
      <PageTitle title="Messages without a case">
        <p className="soft">Answered questions, and messages that still wait</p>
      </PageTitle>
      <Loaded query={messages} empty="No such messages in this run.">
        {(list) => (
          <ul className="talks">
            {list.map((message) => (
              <li key={message.id} className="panel">
                <p className="soft">
                  {message.customer_name}, {BANKS[message.bank_id] ?? message.bank_id}, {time(message.city_at)}
                  {message.intent && `, ${say(message.intent).text}`}
                </p>
                <blockquote>{message.text}</blockquote>
                {message.reply ? (
                  <blockquote className="ours">{message.reply}</blockquote>
                ) : (
                  <p className="badge wait">Not answered yet</p>
                )}
                {message.sources.length > 0 && (
                  <p className="soft">Based on: {message.sources.map((source) => source.title).join(", ")}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </>
  );
}
