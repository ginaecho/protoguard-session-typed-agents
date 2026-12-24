# Trip Coordination Workflow Requirements Document

A trip is booked as one all-or-nothing transaction across four services:
flights, hotels, rental cars, and payment authorizations. Either every service
holds what it supplies and the trip is booked, or nothing is held at all. A
partial reservation — a traveler with a flight and no hotel, or a charge
against a trip that never happened — is what this workflow prevents.

The trip booking workflow must involve temporary holds on resources (flight seats, hotel rooms, rental vehicles, and credit card funds) before confirming the reservation. If all services successfully hold their respective resources, the trip is finalized and each service confirms the reservation. However, if even a single service fails to hold its resource, all holds are released, the trip is not booked, and no charges are applied. A central team role, the "Coordinator," oversees this entire process. Additionally, a record of the final outcome, whether the trip was booked or aborted, must be recorded in a ledger system for accountability and monitoring purposes.

To avoid complications or resource allocation issues, it is imperative that no temporary hold is left unresolved. Every service that places a hold must receive clear instructions on how to proceed, based on the outcome of the overall booking attempt.

---

## Workflow Overview

The trip booking workflow consists of the following high-level steps:

1. **Initiation**: The Coordinator starts the process by requesting temporary holds from all relevant services:
   - A flight service to hold a seat
   - A hotel service to hold a room
   - A car rental service to hold a vehicle
   - A payment service to authorize funds on an associated credit card

2. **Feedback Phase**: Each service responds to the Coordinator, confirming whether it was able to successfully place a temporary hold on its resource. These replies must reach the Coordinator reliably.

3. **Decision Phase**:
   - If **all services** successfully placed holds, the Coordinator instructs each service to finalize its reservation or transaction. The trip is then considered fully booked.
   - If **any single service** fails to secure a hold, the Coordinator instructs every service to release any resources or funds they were holding. No further actions are taken, and no part of the trip is booked.

4. **Finalization and Record-Keeping**:
   - If the trip is successfully booked, the Coordinator sends the finalized booking details to a Ledger system to record the transaction.
   - If the trip booking is aborted, the Coordinator informs the Ledger that the transaction did not occur.

The system design mandate is simple: no service should be in an unresolved state. Every temporary hold must conclude with a clear resolution—either confirmed or released—based on the overall decision.

---

## Team Roles and Responsibilities

Each team role has a specific responsibility in the workflow. Below is a detailed breakdown:

### **1. Coordinator**
The Coordinator orchestrates the process and ensures the workflow executes reliably and predictably. Its primary responsibilities include:
- Sending hold requests to each of the other services: flight, hotel, car rental, and payment.
- Collecting responses from all the services about whether their holds were successful.
- Making the final decision to either confirm or release all holds, based on the feedback received.
- Notifying each service of its decision in a timely manner.
- Recording the final outcome with the Ledger.

It is crucial that the Coordinator guarantees every participating service has clarity on its end-state (confirmed or released). Above all, the Coordinator must ensure that partial bookings and unresolved reservations are avoided at all costs.

### **2. Flight Service**
The Flight service is responsible for securing a temporary hold on a seat for the traveler. Its responsibilities include:
- Attempting to place a hold on a flight seat when requested by the Coordinator.
- Reporting back to the Coordinator whether the hold was successful (yes or no) without delay.
- Acting on the Coordinator's final decision:
  - If successful, confirming the held seat as a booked reservation.
  - If the booking is not completed, releasing the held seat promptly.

### **3. Hotel Service**
The Hotel service manages the process of reserving a hotel room for the trip. Its responsibilities include:
- Attempting to hold a specific room when requested by the Coordinator.
- Informing the Coordinator whether the hold attempt was successful (yes or no).
- Acting on the Coordinator’s instructions:
  - Confirming the held room as a booked reservation if the trip proceeds.
  - Releasing the room in the case of a booking cancellation.

### **4. Car Rental Service**
The Car Rental service ensures a vehicle is reserved for the trip. Its responsibilities include:
- Attempting to hold a rental car when requested by the Coordinator.
- Reporting back to the Coordinator whether the car hold was successful (yes or no).
- Following the Coordinator’s instructions:
  - Finalizing the car reservation if the trip is approved.
  - Releasing the car reservation if the trip is canceled.

### **5. Payment Service**
The Payment service manages authorization of the card linked to the booking to hold the required funds. Responsibilities include:
- Attempting to place an authorization hold on the payment card when requested by the Coordinator.
- Informing the Coordinator whether the hold was successful (yes or no).
- Taking appropriate action based on the Coordinator's decision:
  - Capturing the authorized funds if the trip booking is approved.
  - Voiding the authorization if the trip is not booked.

### **6. Ledger**
The Ledger maintains a complete record of the final outcome for integrity and monitoring purposes:
- When the trip is successfully booked, the Coordinator sends the relevant details for confirmation and logging.
- When the trip is not booked, the Coordinator sends a corresponding record of the failed transaction.

---

## Workflow Requirements in Detail

### 1. Initial Hold Requests
The Coordinator must begin the process by sending clear hold requests to:
- The Flight service to temporarily reserve a seat.
- The Hotel service to temporarily reserve a room.
- The Car Rental service to temporarily reserve a vehicle.
- The Payment service to place a payment authorization hold.

This step ensures that the necessary resources for the trip are secured simultaneously in preparation for final confirmation.

### 2. Reporting Hold Results
Each individual service must respond to the Coordinator with a clear confirmation of whether its hold request was successful:
- The Flight service confirms or declines the ability to place a hold on the seat.
- The Hotel service confirms or declines the ability to place a hold on the room.
- The Car Rental service confirms or declines the ability to place a hold on the vehicle.
- The Payment service confirms or declines the ability to place an authorization hold.

Each response must accurately reflect the result of the attempt, so the Coordinator can make an informed decision.

### 3. Decision Phase
Once all responses have been collected, the Coordinator must evaluate the results:
- If **all services report success**, the Coordinator decides to finalize the booking and informs each service to confirm its reservation/transaction.
- If **even one service reports a failure**, the Coordinator cancels the entire booking process and informs each service to release any temporarily held resources.

### 4. Confirming or Releasing Resources
Based on the Coordinator's decision:
- Each service must confirm its hold as a permanent reservation if instructed to do so (flight seat, hotel room, car rental, or payment capture).
- Each service must release its hold if the decision is to abort the booking (cancel the seat, room, or rental car hold, or void the payment authorization).

### 5. Record-Keeping
Finally, the Coordinator must ensure the outcome of the process is communicated to the Ledger:
- For successful bookings, the Ledger must be informed with the finalized transaction details.
- For abortive bookings, the Ledger must be informed that the trip was not booked, and no transactions were processed.

